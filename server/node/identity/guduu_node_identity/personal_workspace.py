# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Optional workspace routes the personal apps use: people, invitations and Main AI control.

Configured with ``personal_workspace`` in the identity configuration. Main AI approvals,
follow-ups and connectors work here. Channel AI replies stay unavailable, because their
model calls still need metering that this server does not include.
"""
from urllib.parse import urlsplit

from sqlalchemy import inspect, select

from . import schema
from .settings import SettingsError

FIELDS = {'matrix_url', 'namespace', 'personal_origin'}
NUMBERS = 10000  # One per account.
NUMBER_SOURCES = ('local', 'guduu')  # Optional field number_source; local by default.


def validate(value):
    if value is None:
        return None
    if type(value) is not dict or set(value) - {'number_source'} != FIELDS or value.get('number_source', 'local') not in NUMBER_SOURCES or not all(type(v) is str and v for v in value.values()):
        raise SettingsError('personal_workspace requires matrix_url, namespace and personal_origin')
    for name in ('matrix_url', 'personal_origin'):
        url = urlsplit(value[name])
        if (url.scheme not in ('http', 'https') or not url.hostname or url.username or url.password
                or url.path not in ('', '/') or url.query or url.fragment):
            raise SettingsError('personal_workspace addresses must be plain service origins')
    return value


def install_numbers(engine, server_name):
    """Give this server its own account numbers once. They are unique on this server only."""
    import secrets
    import tempfile
    from pathlib import Path

    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    from .number_pool import install_pool, pool
    from .number_registry import NumberRegistry
    if inspect(engine).has_table(pool.name):
        return
    key = Ed25519PrivateKey.generate()
    with tempfile.TemporaryDirectory() as folder:
        registry = NumberRegistry(Path(folder) / 'registry.db')
        registry.install()
        envelope = registry.issue(server_name, 'local-' + secrets.token_hex(8), NUMBERS, key.private_bytes_raw())
    install_pool(engine, envelope, server_name, key.public_key().public_bytes_raw())


def install_schema(engine, server_name, number_source='local'):
    from guduu_node_org import install_schema as install_workspace
    from guduu_node_org import channel_ai_agent_schema, channel_ai_schema, main_ai_control_schema, personal_ai_schema
    install_workspace(engine)
    for module in (channel_ai_schema, personal_ai_schema, channel_ai_agent_schema, main_ai_control_schema):
        module.metadata.create_all(engine)
    from .people import install as install_people
    if number_source == 'guduu':
        # number_refill installs GuDuu's signed blocks and the people directory with the first one.
        return
    install_numbers(engine, server_name)
    install_people(engine)


def mount(app, engine, settings, options, origins):
    if not settings.web_client_url:
        raise SettingsError('personal_workspace requires web_client_url')
    from guduu_node_org import OrganizationService
    from guduu_node_org.ai_model_catalog import PublishedModels
    from guduu_node_org.channel_ai_host import assemble
    from guduu_node_org.channel_ai_web import blueprint as channel_ai_blueprint
    from guduu_node_org.workspace import MatrixWorkspaceVerifier, WorkspaceAssociations
    from guduu_node_org.workspace_ai_settings import WorkspaceAISettings
    from guduu_node_org.workspace_web import blueprint as workspace_blueprint
    from .people_web import blueprint as people_blueprint

    def subject_kind(address):
        with engine.connect() as conn:
            return conn.execute(select(schema.account.c.kind).where(
                schema.account.c.address == address, schema.account.c.status == 'active')).scalar_one_or_none()

    web = urlsplit(settings.web_client_url)
    origins = set(origins) | {f'{web.scheme}://{web.netloc}'}
    service = OrganizationService(engine, namespace=options['namespace'], subject_kind=subject_kind)
    verifier = MatrixWorkspaceVerifier(base_url=options['matrix_url'], server_name=settings.server_name,
                                       subject_kind=subject_kind)
    associations = WorkspaceAssociations(service, verifier)
    models = WorkspaceAISettings(associations, settings.master_key, PublishedModels(None))
    channel_ai = assemble(associations, models, {'rooms': [], 'default_model': 'not-configured', 'max_turns': 20,
                                                 'personal_channels': True},
                          personal_control_origin=options['personal_origin'])
    app.register_blueprint(people_blueprint(engine, verifier, origins, app.extensions['guduu_account_allowed']))
    app.register_blueprint(workspace_blueprint(associations, origin=origins))
    app.register_blueprint(channel_ai_blueprint(channel_ai, origins))
