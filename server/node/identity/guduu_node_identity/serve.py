# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Runtime entrypoint.

Production: `gunicorn 'guduu_node_identity.serve:app_from_env()'`; `GUDUU_IDENTITY_CONFIG` specifies the configuration-file path.
Create tables in a new database: `python -m guduu_node_identity.serve --install-schema`。

The configuration file contains only non-secret values and paths to key files. Secrets (master key, signing key, client secret, database URL, and SMTP configuration)
are stored in operator-injected files with mode 0600.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from typing import Any, Optional

from sqlalchemy import Engine, create_engine

from guduu_editions.files import read_operator_file
from guduu_edition_global import assemble_global_edition

from .schema import install_schema
from .settings import IdentitySettings, SettingsError, read_secret_file
from .web import create_app

CONFIG_ENV = "GUDUU_IDENTITY_CONFIG"
_REQUIRED = {
    "issuer",
    "server_name",
    "master_key_path",
    "master_key_version",
    "signing_key_path",
    "client_id",
    "client_secret_path",
    "redirect_uris",
    "database_url_path",
}
_OPTIONAL = {'passkey_origin', 'mail_relay_config_path', 'trusted_proxy_count', 'signing_rotation', 'identity_static_path', 'node_discovery', 'test_access', 'smtp_config_path', 'social_login', 'oem_public_dir', 'trust_operators', 'revocation_worker', 'web_client_url', 'federation_config_path', 'region_gate', 'mfa_enrollment', 'oem_smtp_config_path', 'server_access', 'session_revocation', 'identity_login_path'}
_OPTIONAL.update({'trust_operator_bindings', 'admin_bootstrap_email', 'finance_admin_config_path', 'node_admin_config_path', 'review_login_path', 'node_deployment', 'activation_receipt_path'})

_OPTIONAL |= {'personal_workspace'}


def load_config(path: str) -> dict:
    with open(path, encoding="utf-8") as handle:
        raw = handle.read(64 * 1024 + 1)
    if len(raw) > 64 * 1024:
        raise SettingsError("配置文件過大")
    try:
        config = json.loads(raw)
    except json.JSONDecodeError:
        raise SettingsError("配置文件不是合法 JSON") from None
    if not isinstance(config, dict):
        raise SettingsError("配置文件必須是 JSON 對象")
    missing = _REQUIRED - set(config)
    unknown = set(config) - _REQUIRED - _OPTIONAL - {'node_monitor_directory'}
    if missing or unknown:
        raise SettingsError(f"配置字段不符：缺少 {sorted(missing)}，未知 {sorted(unknown)}")
    if not isinstance(config["redirect_uris"], list) or not all(isinstance(u, str) for u in config["redirect_uris"]):
        raise SettingsError("redirect_uris 必須是字符串數組")
    if config.get("identity_static_path", "/static") not in ("/static", "/identity-static"):
        raise SettingsError("Invalid identity static path")
    if config.get("identity_login_path", "/login") not in ("/login", "/identity/login"):
        raise SettingsError("Invalid identity login path")
    if 'review_login_path' in config:
        from pathlib import Path
        if not isinstance(config['review_login_path'], str) or not Path(config['review_login_path']).is_absolute():
            raise SettingsError('Review login requires an absolute operator secret file path')
    from .node_discovery import validate
    validate(config.get("node_discovery"))
    from .server_access import configuration as server_access_configuration
    server_access_configuration(config.get('server_access'))
    if 'admin_bootstrap_email' in config:
        from .admin_bootstrap import validated_email
        validated_email(config['admin_bootstrap_email'])
        if config.get('trust_operators') or config.get('trust_operator_bindings'):
            raise SettingsError('First administrator setup cannot replace existing operators')
    if config.get('trust_operator_bindings') is not None and not config.get('trust_operators'):
        raise SettingsError('Operator source bindings require explicitly configured operators')
    if config.get('server_access') and (not (config.get('trust_operators') or config.get('admin_bootstrap_email')) or not config.get('node_discovery')):
        raise SettingsError('Server admission requires node discovery and explicit trust operators')
    if 'test_access' in config:
        access = config['test_access']
        if (not isinstance(access, dict) or not {'owners'} <= set(access) or set(access) - {'owners', 'reusable_code_hash_path'} or
                config.get('server_access', {}).get('mode') != 'invite' or config.get('home_directory')):
            raise SettingsError('Private test access requires invitation mode and isolation from the formal directory')
    if 'node_deployment' in config:
        from .node_setup import validate as validate_deployment
        validate_deployment(config['node_deployment'])
        if not config.get('admin_bootstrap_email'):raise SettingsError('Fresh deployment requires verified administrator bootstrap')
    if 'node_monitor_directory' in config:
        from .node_monitor import private_directory
        private_directory(config['node_monitor_directory'])
    if 'oem_public_dir' in config:
        from .oem_public import validate_dir
        config['oem_public_dir'] = validate_dir(config['oem_public_dir'])
    return config
























def engine_from_config(config: dict) -> Engine:
    url = read_operator_file(config["database_url_path"]).decode("utf-8").strip()
    if not url.startswith("postgresql+psycopg://"):
        raise SettingsError("Database URL must use postgresql+psycopg://")
    options = {}
    engine = create_engine(url, pool_pre_ping=True, pool_size=5, max_overflow=5, **options)
    return engine


def build_app(config: dict, *, message_delivery: Optional[Any] = None, engine: Optional[Engine] = None):
    settings = IdentitySettings.from_files(
        issuer=config["issuer"],
        server_name=config["server_name"],
        master_key_path=config["master_key_path"],
        master_key_version=int(config["master_key_version"]),
        signing_key_path=config["signing_key_path"],
        client_id=config["client_id"],
        client_secret_path=config["client_secret_path"],
        redirect_uris=tuple(config["redirect_uris"]),
        trusted_proxy_count=int(config.get("trusted_proxy_count", 0)),
        web_client_url=config.get("web_client_url"),
    )
    from .federation_config import load_federation
    federation = load_federation(config.get("federation_config_path"), settings)
    from .oidc_email_scope import apply_email_scope
    federation = apply_email_scope(federation, config.get("federation_config_path"))
    edition = assemble_global_edition(
        smtp_config_path=config.get("smtp_config_path"),
        mail_relay_config_path=config.get("mail_relay_config_path"),
        oem_smtp_config_path=config.get("oem_smtp_config_path"),
        message_delivery=message_delivery,
        allow_trusted_node_login=bool(federation.providers)
    )
    from .node_setup import NodeSetup
    runtime_engine = engine if engine is not None else engine_from_config(config)
    from .node_discovery import validate, mount
    discovery = validate(config.get('node_discovery'))
    if discovery and 'workspace' in discovery['capabilities'] and not config.get('personal_workspace'):
        raise SettingsError('Workspace capability requires the workspace service')
    revocation = None
    if config.get('session_revocation') is not None:
        from .session_revocation import SessionRevocation
        if type(config['session_revocation']) is not bool:
            raise SettingsError('session_revocation must be boolean')
        if config['session_revocation']:
            from .revocation_worker import validate_worker_config
            try:
                validate_worker_config(config.get('revocation_worker'))
            except (ValueError, TypeError) as error:
                raise SettingsError('Enabled session revocation requires valid worker configuration') from error
            revocation = SessionRevocation(runtime_engine, settings, federation)
    trust = None
    if "trust_operators" in config or "admin_bootstrap_email" in config:
        from .trust_management import TrustManagement
        from .admin_bootstrap import AdminBootstrap
        bootstrap = AdminBootstrap(runtime_engine, config["admin_bootstrap_email"], settings.server_name) if "admin_bootstrap_email" in config else None
        trust = TrustManagement(runtime_engine, federation, config.get("trust_operators", []), config.get("trust_operator_bindings"), bootstrap=bootstrap)
    rotation = None
    if 'signing_rotation' in config:
        from .signing_rotation import SigningRotation
        options = config['signing_rotation']
        if not isinstance(options, dict) or set(options) != {'directory', 'interval_seconds'}:
            raise SettingsError('signing_rotation requires directory and interval_seconds')
        rotation = SigningRotation(options['directory'], settings.signing_key, settings.issuer,
                                   interval=options['interval_seconds'])
    if type(config.get('mfa_enrollment', False)) is not bool:
        raise SettingsError('mfa_enrollment must be boolean')
    admission = None
    if config.get('server_access'):
        from .server_access import ServerAccess
        admission = ServerAccess(runtime_engine, config['server_access']['mode'])
    social = None
    if type(config.get('social_login', False)) is not bool:
        raise SettingsError('social_login must be boolean')
    if config.get('social_login'):
        if not trust:
            raise SettingsError('Social login administration requires explicit local operators')
        from .social_login import SocialLogin
        from guduu_edition_global.social_login import SocialProviders
        social = SocialLogin(runtime_engine, settings, SocialProviders())
    social_admin = None
    if os.environ.get('GUDUU_SOCIAL_ADMIN_CONFIG'):
        if not social: raise SettingsError('Platform social administration requires social login')
        from .social_admin import PlatformSocialAdmin
        admin_config = json.loads(read_secret_file(os.environ['GUDUU_SOCIAL_ADMIN_CONFIG']))
        social_admin = PlatformSocialAdmin(read_secret_file(admin_config['key_path']), admin_config['return_url'])
    region = None
    try:
        from .region_gate import RegionGate, configuration as region_configuration
        region_setting = region_configuration(config.get('region_gate'))
    except ValueError as error:
        raise SettingsError(str(error)) from None
    if region_setting and region_setting['country_database'] is None:
        if settings.trusted_proxy_count < 1:
            # Without a proxy the visitor could choose the header.
            raise SettingsError('region_gate.country_from_proxy needs trusted_proxy_count')
        region = RegionGate(None, region_setting['blocked_countries'])
    elif region_setting:
        from guduu_edition_global.geolite_country import open_country_lookup
        try:
            region = RegionGate(open_country_lookup(region_setting['country_database']), region_setting['blocked_countries'])
        except (OSError, ValueError) as error:
            # A configured but unusable database must not silently allow every sign-in.
            raise SettingsError('region_gate country database unusable: ' + type(error).__name__) from None
    from .test_access import TestAccess
    test_access = TestAccess(runtime_engine, config['test_access']['owners'], reusable_code_hash_path=config['test_access'].get('reusable_code_hash_path')) if 'test_access' in config else None
    setup=NodeSetup(runtime_engine,config['node_deployment'],config.get('activation_receipt_path')) if config.get('node_deployment') else None
    review_login = None
    if 'review_login_path' in config:
        from .review_login import ReviewLogin
        review_login = ReviewLogin.load(config['review_login_path'])
        if (review_login.address in config.get('trust_operators', [])
                or review_login.address in config.get('test_access', {}).get('owners', [])
                or review_login.email == config.get('admin_bootstrap_email')):
            raise SettingsError('Review account must not be a node operator or bootstrap administrator')
    app = create_app(settings, runtime_engine, edition, region_gate=region, identity_static_path=config.get("identity_static_path", "/static"), identity_login_path=config.get("identity_login_path", "/login"), test_access=test_access, review_login=review_login, social_login=social, social_admin=social_admin, mfa_enrollment=config.get('mfa_enrollment', False), passkey_origin=config.get('passkey_origin'), federation=federation,
                     node_setup=setup,
                     signing_rotation=rotation, trust_management=trust, session_revocation=revocation,
                     node_monitor_directory=config.get('node_monitor_directory'),
                     web_node_origin=discovery['origin'] if discovery else None, server_access=admission, connection_discovery=discovery)
    if config.get('finance_admin_config_path'):
        from .finance_directory import mount as mount_finance_directory
        mount_finance_directory(app,runtime_engine,config['finance_admin_config_path'])
    if config.get('node_admin_config_path'):
        if trust is None:
            raise SettingsError('Reviewed administrators require trust management')
        from .node_admin_control import ReviewedOperators
        reviewed = ReviewedOperators(runtime_engine, settings.server_name, trust.configured_operators)
        reviewed.mount(app, config['node_admin_config_path'])
        trust.reviewed_operators = reviewed
    if revocation:
        app.extensions["guduu_session_revocation"] = revocation
    if discovery:
        if discovery.get('identity_origin', settings.issuer) != settings.issuer:
            raise SettingsError('Node identity origin must match this issuer')
        mount(app, discovery, server_access=admission, node_setup=setup)
    if config.get('oem_public_dir'):
        from .oem_public import mount as mount_oem_public
        mount_oem_public(app, config['oem_public_dir'])
    from .personal_workspace import mount as mount_workspace, validate as validate_workspace
    workspace = validate_workspace(config.get('personal_workspace'))
    if workspace:
        mount_workspace(app, runtime_engine, settings, workspace, discovery['oauth_clients'] if discovery else ())
    return app


def passkey_web_config(config: dict, path: str) -> dict:
    """Only the web process reads this optional operator-owned sidecar.

    Older background workers keep their unchanged shared Identity config.
    """
    sidecar = path + ".passkeys"
    if not os.path.lexists(sidecar):
        return config
    try:
        value = json.loads(read_operator_file(sidecar, max_bytes=4096))
    except (ValueError, UnicodeError) as error:
        raise SettingsError("Invalid passkey web configuration") from error
    if type(value) is not dict or set(value) != {"origin"} or type(value["origin"]) is not str:
        raise SettingsError("Passkey web configuration requires one explicit origin")
    from urllib.parse import urlsplit
    origin = value["origin"]
    url = urlsplit(origin)
    if (url.scheme != "https" or not url.hostname or url.username or url.password
            or url.path not in ("", "/") or url.query or url.fragment):
        raise SettingsError("Passkey web configuration requires an HTTPS origin")
    if config.get("passkey_origin", origin) != origin:
        raise SettingsError("Conflicting passkey origins")
    return {**config, "passkey_origin": origin}


def finance_web_config(config: dict, path: str) -> dict:
    """Finance HTTP configuration must not change older workers' shared schema."""
    sidecar = path + ".finance"
    if not os.path.lexists(sidecar):
        return config
    value = json.loads(read_operator_file(sidecar, max_bytes=4096))
    allowed = {"finance_admin_config_path", "node_admin_config_path"}
    if type(value) is not dict or set(value) != allowed:
        raise SettingsError("Explicit finance web configuration required")
    for key, item in value.items():
        if type(item) is not str or not os.path.isabs(item) or config.get(key, item) != item:
            raise SettingsError("Invalid finance web configuration path")
    return {**config, **value}


def app_from_env():
    path = os.environ.get(CONFIG_ENV)
    if not path:
        raise SettingsError(f"未設置 {CONFIG_ENV}")
    config = finance_web_config(passkey_web_config(load_config(path), path), path)
    # Scope the optional view to the web process: older workers can keep reading
    # their unchanged shared Identity config and do not need the monitor mount.
    directory = os.environ.get('GUDUU_NODE_MONITOR_DIRECTORY')
    if directory is not None:
        from .node_monitor import private_directory
        private_directory(directory)
        config = {**config, 'node_monitor_directory': directory}
    if os.environ.get('GUDUU_SOCIAL_LOGIN') == '1':
        config = {**config, 'social_login': True}
    return build_app(config)


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(prog="guduu_node_identity.serve")
    parser.add_argument("--install-revocation-schema", action="store_true", help="顯式安裝跨節點會話撤銷表")
    parser.add_argument("--install-trust-schema", action="store_true", help="顯式安裝節點信任策略與審計表")
    parser.add_argument("--install-federation-schema", action="store_true", help="顯式安裝可選跨節點身份映射及登錄事務表")
    parser.add_argument("--install-mfa-schema", action="store_true", help="Explicitly install MFA tables before enabling enrollment")
    parser.add_argument("--install-test-access-schema", action="store_true", help="Explicitly install private test invitation tables; does not admit accounts")
    parser.add_argument("--install-server-access-schema", action="store_true", help="Explicitly install server invitation table")
    parser.add_argument("--install-schema", action="store_true", help="為新庫建表（已有表不修改）")
    parser.add_argument("--install-social-login-schema", action="store_true", help="Explicitly install optional social login tables")
    parser.add_argument("--install-admin-bootstrap-schema", action="store_true", help="Initialize the nominated first administrator; never replace an operator")
    parser.add_argument("--install-node-admin-control-schema", action="store_true", help="Install reviewed operator state; existing operators remain effective")
    parser.add_argument("--install-finance-directory-schema", action="store_true", help="Install signed finance directory nonce table")
    args = parser.parse_args(argv)
    if not args.install_node_admin_control_schema and not args.install_finance_directory_schema and not args.install_admin_bootstrap_schema and not args.install_test_access_schema and not args.install_social_login_schema and not args.install_server_access_schema and not args.install_mfa_schema and not args.install_schema and not args.install_federation_schema and not args.install_trust_schema and not args.install_revocation_schema:
        parser.error("請用 gunicorn 運行服務；本命令只支持 --install-schema")
    path = os.environ.get(CONFIG_ENV)
    if not path:
        print(f"未設置 {CONFIG_ENV}", file=sys.stderr)
        return 2
    config = load_config(path)
    engine = engine_from_config(config)
    try:
        if args.install_mfa_schema:
            from .mfa import install_schema as install_mfa_schema
            install_mfa_schema(engine)
            print("MFA schema ready; do not roll back to a runtime without MFA enforcement")
        if args.install_schema:
            install_schema(engine)
            from .agents import install_schema as install_agent_schema
            install_agent_schema(engine)
            if config.get('personal_workspace'):
                from .personal_workspace import install_schema as install_workspace_schema
                install_workspace_schema(engine, config['server_name'], config['personal_workspace'].get('number_source', 'local'))
                print('personal workspace schema ready')
        if args.install_revocation_schema:
            from .session_revocation import install_schema as install_revocation_schema
            install_revocation_schema(engine)
            print("session revocation schema ready")
        if args.install_social_login_schema:
            from .social_login import install_schema as install_social_schema
            install_social_schema(engine)
            return 0
        if args.install_trust_schema:
            from .trust_management import install_schema as install_trust_schema
            install_trust_schema(engine)
            print("trust management schema ready")
        if args.install_test_access_schema:
            from .test_access import install_schema as install_test_access_schema
            install_test_access_schema(engine)
            print("private test admission schema ready; no accounts admitted")
        if args.install_server_access_schema:
            from .server_access import install_schema as install_server_access_schema
            install_server_access_schema(engine)
            print("server admission schema ready")
        if args.install_node_admin_control_schema:
            from .node_admin_control import install as install_reviewed_operators
            install_reviewed_operators(engine)
            print("reviewed operator schema ready; existing operators unchanged")
        if args.install_finance_directory_schema:
            from .finance_directory import metadata as finance_directory_metadata
            finance_directory_metadata.create_all(engine)
            print("finance directory schema ready")
        if args.install_admin_bootstrap_schema:
            from .admin_bootstrap import install as install_admin_bootstrap
            from .trust_management import install_schema as install_trust_schema
            from .federation_store import install_schema as install_federation_schema
            install_admin_bootstrap(engine, config["admin_bootstrap_email"], config.get("trust_operators", []))
            install_trust_schema(engine)
            install_federation_schema(engine)
            if config.get('node_deployment'):
                from .node_setup import install as install_node_setup
                install_node_setup(engine,config['node_deployment'])
        if args.install_federation_schema:
            from .federation_store import install_schema as install_federation_schema
            install_federation_schema(engine)
            print("federation schema ready")
    finally:
        engine.dispose()
    if args.install_schema:
        print("identity schema ready")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
