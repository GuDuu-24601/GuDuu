# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""GuDuu Identity HTTP entrypoints: OIDC endpoints and email-code sign-in pages."""

from __future__ import annotations

import hmac
import secrets
import time
from datetime import timedelta
from typing import Callable, Optional
from urllib.parse import urlsplit, urlencode, parse_qs
import base64
import hashlib

from authlib.integrations.flask_oauth2 import current_token
from authlib.oauth2 import OAuth2Error
from authlib.oidc.core import UserInfo
from flask import abort, Flask, g, jsonify, redirect, render_template, request, session
from sqlalchemy import Engine, inspect
from werkzeug.middleware.proxy_fix import ProxyFix

from guduu_editions import EditionAssembly

from .oidc import ID_TOKEN_ALG, SUPPORTED_SCOPES, build_oidc
from .service import IdentityError, IdentityService
from .localization import LANGUAGES, normalize_locale, translate
from .settings import IdentitySettings
from .store import IdentityStore
from .login_flow import LoginFlows
from .region_gate import COUNTRY_HEADER, ENDPOINTS as REGION_ENDPOINTS

SESSION_LIFETIME = timedelta(hours=12)
# Absolute limit from the last fresh sign-in, independent of cookie refresh.
SESSION_MAX_AGE = int(SESSION_LIFETIME.total_seconds())
_MAX_RESUME_QUERY = 4096


def create_app(
    settings: IdentitySettings,
    engine: Engine,
    edition: EditionAssembly,
    clock: Callable[[], float] = time.time,
    *,
    organization_service=None,
    server_access=None,
    region_gate=None,
    connection_discovery=None,
    federation=None,
    signing_rotation=None,
    trust_management=None,
    node_setup=None,
    session_revocation=None,
    node_monitor_directory=None,
    web_node_origin: str | None = None,
    mfa_enrollment: bool = False,
    passkey_origin: str | None = None,
    social_login=None,
    social_admin=None,
    identity_static_path="/static",
    identity_login_path="/login",
    test_access=None,
    review_login=None,
) -> Flask:
    if identity_static_path not in ("/static", "/identity-static"):
        raise ValueError("Invalid identity static path")
    if identity_login_path not in ("/login", "/identity/login"):
        raise ValueError("Invalid identity login path")
    app = Flask(__name__, static_url_path=identity_static_path)
    app.config.update(
        SECRET_KEY=settings.session_secret,
        SESSION_COOKIE_NAME="guduu_identity",
        SESSION_COOKIE_SECURE=settings.secure_cookies,
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
        PERMANENT_SESSION_LIFETIME=SESSION_LIFETIME,
        MAX_CONTENT_LENGTH=16 * 1024,
    )
    if settings.trusted_proxy_count:
        n = settings.trusted_proxy_count
        app.wsgi_app = ProxyFix(app.wsgi_app, x_for=n, x_proto=n)  # type: ignore[method-assign]

    from .federation_config import Federation
    from .federation_store import FederationStore
    from . import federation as federation_protocol
    federation = trust_management or federation or Federation()
    federation_store = FederationStore(engine, settings) if session_revocation or trust_management or federation.providers or federation.clients or inspect(engine).has_table('identity_federation_link') else None
    store = IdentityStore(engine)
    def review_allowed(account):
        bootstrap = getattr(trust_management, 'bootstrap', None)
        return (account.address not in getattr(trust_management, 'operators', ())
                and account.address not in getattr(test_access, 'owners', ())
                and account.email != getattr(bootstrap, 'email', None))
    service = IdentityService(settings, store, edition, clock, test_access=test_access,
                              review_login=review_login, review_allowed=review_allowed)
    login_flows = LoginFlows(settings.session_secret)
    mfa = service.mfa
    if mfa_enrollment and mfa is None:
        from .schema import SchemaError
        raise SchemaError("Explicit MFA schema installation is required")

    def account_allowed(address):
        if test_access and not test_access.allowed(address):
            return False
        issuer = federation_store.issuer_for(address) if federation_store else None
        return (session_revocation is None or session_revocation.ready(address)) and (trust_management is None or trust_management.account_allowed(address)) and (issuer is None or any(p.issuer == issuer for p in federation.providers))

    app.extensions['guduu_account_allowed'] = account_allowed

    def user_info(address: str, scope: str) -> Optional[UserInfo]:
        account = store.account_by_address(address)
        if account is None or account.status != "active" or not account_allowed(address):
            return None
        scopes = set((scope or "").split())
        info = UserInfo(sub=account.address)
        if "profile" in scopes:
            info["name"] = account.display_name
        if "email" in scopes and account.email:
            info["email"] = account.email
            info["email_verified"] = True
        return info

    server, protector, jwks = build_oidc(app, settings, store, user_info, clock, federation_clients=federation.clients,
                                          external_account=federation_store.is_external if federation_store else None,
                                          account_allowed=account_allowed, signing_rotation=signing_rotation, session_revocation=session_revocation)

    redirect_origins = sorted(
        {f"{urlsplit(u).scheme}://{urlsplit(u).netloc}" for c in (settings.client, *federation.clients) for u in c.redirect_uris}
    )
    redirect_origins.extend(p.issuer for p in federation.providers)
    web_entry = f"{settings.web_client_url.rstrip('/')}/login?continue=1" if settings.web_client_url else None
    if web_node_origin is not None:
        from .node_discovery import origin
        fixed_node = origin(web_node_origin)
        if web_entry:
            web_entry += '&' + urlencode({'node': fixed_node})
    if settings.web_client_url:
        entry = urlsplit(settings.web_client_url)
        redirect_origins.append(f"{entry.scheme}://{entry.netloc}")
    csp = (
        "default-src 'none'; connect-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; font-src 'self'; img-src 'self'; frame-ancestors 'none'; "
        "base-uri 'none'; form-action 'self' " + " ".join(redirect_origins)
    )

    def now() -> int:
        return int(clock())

    def client_ip() -> str:
        return request.remote_addr or ""

    def csrf_token() -> str:
        token = session.get("csrf")
        if not token:
            token = secrets.token_urlsafe(32)
            session["csrf"] = token
        return token

    def check_csrf() -> None:
        expected = session.get("csrf")
        submitted = request.form.get("csrf", "")
        if not expected or not hmac.compare_digest(expected, submitted):
            raise IdentityError("IDENTITY_CSRF", "頁面已過期，請重試", 400)

    def current_address() -> Optional[str]:
        address = session.get("address")
        source = session.get('federation_source')
        if source:
            provider = federation.provider(source)
            if provider is None or session.get('federation_fingerprint') != provider.fingerprint:
                session.clear()
                return None
        if not address:
            return None
        # The cookie is re-signed on every request; bound the session by the
        # original proof time so a copied cookie cannot be kept alive forever.
        auth_time = session.get("auth_time")
        if type(auth_time) is not int or not 0 <= now() - auth_time <= SESSION_MAX_AGE:
            session.pop("address", None)
            session.pop("auth_time", None)
            return None
        if session_revocation and not session_revocation.allowed(address, session.get("auth_time")):
            session.clear()
            return None
        account = store.account_by_address(address)
        if account is None or account.status != "active" or not account_allowed(address):
            session.pop("address", None)
            session.pop("auth_time", None)
            return None
        if mfa and session.get('mfa_generation', 0) != mfa.state(address)[0]:
            session.clear()
            return None
        return address

    def locale():
        # Explicit allowlisted preference wins; unsupported browser languages use English.
        selected = request.cookies.get("guduu_language")
        if selected in LANGUAGES:
            return selected
        for language, quality in request.accept_languages:
            code = normalize_locale(language)
            if quality > 0 and code:
                return code
        return "en"

    def page(template: str, status: int = 200, **context):
        selected = locale()
        t = lambda key, **values: translate(selected, key, **values)
        for field in ("message", "node_error"):
            if context.get(field):
                context[field] = t(context[field])
        return_path = request.path if request.path in (identity_login_path, "/signup", "/login/verify", "/", "/account/security", "/account/mfa", "/login/mfa") else identity_login_path
        auth_flow = context.pop("auth_flow", "")
        auth_url = lambda path: path + ("?" + urlencode({"flow": auth_flow}) if auth_flow else "")
        response = app.make_response((render_template(template, csrf=csrf_token(), auth_flow=auth_flow, auth_url=auth_url, node_host=urlsplit(settings.issuer).netloc, web_entry=web_entry, locale=selected, languages=LANGUAGES, language_return=return_path, t=t, passkeys_enabled=bool(passkey_origin and request.host_url.rstrip("/") == passkey_origin.rstrip("/")), social_enabled=social_login is not None, social_providers=social_login.available() if social_login else [], identity_providers=federation.providers, test_access_enabled=test_access is not None, test_access_owner=bool(test_access and current_address() in test_access.owners), server_access_mode=server_access.mode if server_access else None, **context), status))
        response.headers["Content-Language"] = selected
        return response

    if test_access:
        test_access.mount(app, current_address, check_csrf, page, now)

    if trust_management:
        trust_management.mount(app, current_address, check_csrf, page, now, federation_store, session_revocation, node_monitor_directory, settings.issuer)

    if server_access and trust_management:
        server_access.mount_admin(app, trust_management.operators, current_address, federation, federation_store, check_csrf, page, now,
                                  lambda address: trust_management.can_operate(address, federation_store))

    if node_setup:
        node_setup.mount(app,trust_management,current_address,check_csrf,page,now,federation_store,settings.issuer)

    @app.get('/node-admin/setup')
    def administrator_setup():
        bootstrap = getattr(trust_management, 'bootstrap', None)
        if not bootstrap:
            abort(404)
        address = current_address()
        person = store.account_by_address(address) if address else None
        nominated = bool(person and person.email == bootstrap.email)
        response = page('admin_setup.html', admin_email=bootstrap.email if nominated else None,
                        admin_complete=bool(nominated and trust_management.can_operate(address, federation_store)),
                        admin_login=identity_login_path, organization_setup_enabled=node_setup is not None)
        response.headers['Cache-Control'] = 'no-store'
        return response

    @app.get('/connect')
    def server_connect():
        from guduu_identity import is_account_address
        if not server_access or not connection_discovery:
            abort(404)
        if set(request.args) - {'intent', 'auto'} != {'issuer', 'subject', 'shell'} or any(len(request.args.getlist(k)) != 1 for k in request.args):
            abort(400)
        provider = next((p for p in federation.providers if p.issuer == request.args['issuer']), None)
        if not provider or not is_account_address(request.args['subject']) or request.args['shell'] not in connection_discovery['oauth_clients']:
            abort(403)
        if request.args.get('auto', '') not in ('', '1'):
            abort(400)
        intent = request.args.get('intent', '')
        if len(intent) > 64 or any(c not in '0123456789abcdef-' for c in intent):
            abort(400)
        return page('server_connect.html', auto_connect=request.args.get('auto') == '1', provider=provider, source_subject=request.args['subject'], return_origin=request.args['shell'], connection_intent=request.args.get('intent', ''))

    @app.post("/language")
    def choose_language():
        check_csrf()
        selected = request.form.get("language")
        if selected not in LANGUAGES:
            return page("error.html", 400)
        target = request.form.get("return_path")
        target = target if target in (identity_login_path, "/signup", "/login/verify", "/", "/account/security", "/account/mfa", "/login/mfa") else identity_login_path
        flow, _ = submitted_flow()
        response = redirect(flow_url(target, flow))
        response.set_cookie("guduu_language", selected, max_age=31536000, secure=settings.secure_cookies, httponly=True, samesite="Lax")
        return response

    def new_flow() -> str:
        return login_flows.encode({"resume": session.get("resume"), "created_at": session.get("resume_created_at"),
                                   "required_after": session.get("login_required_after")}, csrf_token(), now())

    def submitted_flow():
        value = request.form.get("flow", "") if request.method == "POST" else request.args.get("flow", "")
        return value, login_flows.decode(value, csrf_token(), now()) if value else {}

    def flow_url(path: str, flow: str) -> str:
        return path + ("?" + urlencode({"flow": flow}) if flow else "")

    def after_login_target(context=None) -> str:
        if mfa_enrollment and context and context.get("return_to") == "/account/mfa":
            return "/account/mfa"
        # New forms carry their own encrypted continuation, independent of any
        # other tab's cookie updates. Keep old in-flight forms compatible.
        resume = session.pop("resume", None)
        created_at = session.pop("resume_created_at", None)
        if context is not None:
            resume, created_at = context.get("resume"), context.get("created_at")
        # Match the client PKCE lifetime; legacy/abandoned flows must start fresh.
        if resume and type(created_at) is int and 0 <= now() - created_at < 600:
            return f"/oauth2/authorize?{resume}"
        return web_entry or "/"

    @app.after_request
    def security_headers(response):
        response.headers["Cache-Control"] = "no-store"
        response.headers["Pragma"] = "no-cache"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Content-Security-Policy"] = csp
        return response

    if region_gate is not None:
        @app.before_request
        def refuse_listed_region():
            # Sign-in, registration and new authorizations only; signed-in pages are unaffected.
            if request.endpoint not in REGION_ENDPOINTS or (request.method != 'POST' and request.endpoint != 'authorize'):
                return None
            country = region_gate.refused(client_ip(), request.headers.get(COUNTRY_HEADER))
            if country is None:
                return None
            # The country code is the evidence for the decision; nothing else is kept.
            store.record_event('region_refused', ip=client_ip(), ok=False, detail=country, now=now())
            raise IdentityError('IDENTITY_REGION_UNAVAILABLE', 'region.unavailable', 403)

    @app.errorhandler(IdentityError)
    def identity_error(error: IdentityError):
        return page("error.html", error.status, message=str(error))

    # ── OIDC ────────────────────────────────────────────────────────

    @app.get("/.well-known/openid-configuration")
    def discovery():
        issuer = settings.issuer
        response = jsonify(
            issuer=issuer,
            **({"guduu_mfa_management_uri": f"{issuer}/account/mfa"} if mfa_enrollment else {}),
            authorization_endpoint=f"{issuer}/oauth2/authorize",
            token_endpoint=f"{issuer}/oauth2/token",
            userinfo_endpoint=f"{issuer}/oauth2/userinfo",
            jwks_uri=f"{issuer}/oauth2/jwks",
            response_types_supported=["code"],
            response_modes_supported=["query"],
            grant_types_supported=["authorization_code"],
            subject_types_supported=["public"],
            id_token_signing_alg_values_supported=[ID_TOKEN_ALG],
            scopes_supported=list(SUPPORTED_SCOPES),
            token_endpoint_auth_methods_supported=["client_secret_basic", "client_secret_post"],
            code_challenge_methods_supported=["S256"],
            claims_supported=["sub", "name", "email", "email_verified", "auth_time", "nonce"],
            prompt_values_supported=["none", "login"],
        )

        # Public discovery metadata only; no cookies or private account data.
        response.headers['Access-Control-Allow-Origin'] = '*'
        return response

    @app.get("/oauth2/signing-keys")
    def signing_keys_endpoint():
        if not signing_rotation:
            return jsonify(error="rotation_not_enabled"), 404
        return jsonify(bundle=signing_rotation.bundle(now()))

    @app.get("/oauth2/jwks")
    def jwks_endpoint():
        return jsonify(signing_rotation.snapshot(now())[1] if signing_rotation else jwks)

    @app.route("/oauth2/authorize", methods=['GET', 'POST'])
    def authorize():
        params = request.args if request.method == 'GET' else request.form
        if request.method == 'POST':
            check_csrf()
            if request.args:
                raise IdentityError('IDENTITY_REQUEST_INVALID', 'federation.failed', 400)
        if any(len(params.getlist(k)) != 1 for k in params):
            raise IdentityError('IDENTITY_REQUEST_INVALID', 'federation.failed', 400)
        if params.get("code_challenge_method") != "S256" or not params.get("code_challenge"):
            raise IdentityError("IDENTITY_PKCE_REQUIRED", "授權請求缺少 S256 PKCE", 400)
        address = current_address()
        try:
            grant = server.get_consent_grant(end_user=address)
        except OAuth2Error as error:
            return server.handle_error_response(request, error)

        prompts = params.get("prompt", "").split()
        max_age = params.get("max_age", "")
        hint = params.get("login_hint", "")
        needs_login = address is None or bool(hint and hint != address)
        if address is not None:
            auth_time = int(session.get("auth_time", 0))
            marker = session.get("login_required_after")
            if "login" in prompts and (marker is None or auth_time < int(marker)):
                session["login_required_after"] = now()
                needs_login = True
            elif max_age.isdigit() and now() - auth_time > int(max_age):
                needs_login = True
        if needs_login:
            query = urlencode({k: v for k, v in params.items() if k not in ('csrf', 'decision')})
            if len(query) > _MAX_RESUME_QUERY:
                raise IdentityError("IDENTITY_REQUEST_TOO_LARGE", "授權請求過長", 400)
            # Fresh verification also satisfies prompt=login when no session
            # existed on entry; otherwise the resumed request asks twice.
            if "login" in prompts:
                session["login_required_after"] = now()
            session.pop("address", None)
            session["resume"] = query
            session["resume_created_at"] = now()
            return redirect(flow_url(identity_login_path, new_flow()))

        if params.get('client_id') != settings.client.client_id:
            if federation_store.is_external(address):
                raise IdentityError('IDENTITY_DELEGATION_DENIED', 'federation.no_delegation', 403)
            if not 1 <= len(params.get('nonce', '')) <= 255 or params.get('response_mode', 'query') != 'query':
                raise IdentityError('IDENTITY_REQUEST_INVALID', 'federation.failed', 400)
            if request.method == 'GET':
                if 'none' in prompts:
                    from authlib.oauth2.rfc6749.errors import AccessDeniedError
                    return server.handle_error_response(request, AccessDeniedError())
                return page('federation_consent.html', destination=urlsplit(grant.client.get_default_redirect_uri()).netloc,
                            account=store.account_by_address(address), parameters=dict(params))
            if params.get('decision') != 'allow':
                return redirect(identity_login_path)
        session.pop("login_required_after", None)
        g.guduu_auth_time = int(session["auth_time"])
        response = server.create_authorization_response(grant=grant, grant_user=address)
        # MIMEAccept.best sorts parameter specificity ahead of quality. Chromium's
        # signed-exchange entry can win even though ordinary HTML is accepted.
        wants_html = any(kind == 'text/html' and quality > 0 for kind, quality in request.accept_mimetypes)
        if (request.method == 'POST' and params.get('client_id') != settings.client.client_id
                and wants_html and response.status_code == 302):
            # Finish consent on its own origin before a fresh GET to the exact
            # registered callback. Do not carry a cross-site POST redirect chain
            # (and its form-action/cookie restrictions) into the target login.
            return page('federation_return.html', continuation=response.headers['Location'])
        return response

    @app.post("/oauth2/token")
    def token():
        return server.create_token_response()

    @app.route("/oauth2/userinfo", methods=["GET", "POST"])
    @protector("openid")
    def userinfo():
        info = user_info(current_token.address, current_token.scope)
        if info is None:
            return jsonify(error="invalid_token"), 401
        return jsonify(dict(info))

    # ── Sign-in pages ──────────────────────────────────────────────────────

    @app.post('/federation/start/<provider_id>')
    def federation_start(provider_id):
        check_csrf()
        provider = federation.provider(provider_id)
        if provider is None:
            raise IdentityError('IDENTITY_PROVIDER_UNKNOWN', 'federation.failed', 400)
        if store.hit_rate('federation-start|' + client_ip(), 600, now()) > 30:
            raise IdentityError('IDENTITY_RATE_LIMITED', 'federation.failed', 429)
        binding = session.get('federation_binding') or secrets.token_urlsafe(32)
        session['federation_binding'] = binding
        connection = None
        invitation = request.form.get('server_invitation', '')
        if len(invitation) > 64:
            abort(400)
        if request.form.get('source_subject') or request.form.get('return_origin'):
            from guduu_identity import is_account_address
            subject, shell = request.form.get('source_subject'), request.form.get('return_origin')
            if not server_access or not connection_discovery or not is_account_address(subject) or shell not in connection_discovery['oauth_clients']:
                abort(400)
            intent = request.form.get('connection_intent', '')
            if len(intent) > 64 or any(c not in '0123456789abcdef-' for c in intent):
                abort(400)
            connection = {'subject': subject, 'shell': shell, 'invitation': invitation, 'intent': intent}
        elif invitation:
            connection = {'invitation': invitation}
        flow, context = submitted_flow()
        state, verifier, nonce = federation_store.begin(provider, binding, now(), connection=connection,
                                                       continuation=context if flow else None)
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b'=').decode()
        callback = settings.issuer + '/federation/callback/' + provider.id
        # Exact-account connections reuse valid source SSO; choosing another
        # provider/account through the generic login still requires fresh proof.
        return redirect(provider.issuer + '/oauth2/authorize?' + urlencode({
            'response_type': 'code', 'client_id': provider.client_id, 'redirect_uri': callback,
            'scope': 'openid profile', 'state': state, 'nonce': nonce,
            'code_challenge': challenge, 'code_challenge_method': 'S256',
            **({'max_age': str(int(SESSION_LIFETIME.total_seconds()))} if connection and connection.get('subject') else {'prompt': 'login'}),
            **({'login_hint': connection['subject']} if connection and connection.get('subject') else {}),
        }))

    @app.get('/federation/callback/<provider_id>')
    def federation_callback(provider_id):
        provider = federation.provider(provider_id)
        state = request.args.get('state', '')
        binding = session.get('federation_binding', '')
        if provider is None or not binding or not 1 <= len(state) <= 128 or any(len(request.args.getlist(k)) != 1 for k in request.args):
            raise IdentityError('IDENTITY_FEDERATION_FAILED', 'federation.failed', 400)
        try:
            transaction = federation_store.consume(provider, state, binding, now())
            code = request.args.get('code', '')
            if request.args.get('error') or not 1 <= len(code) <= 2048:
                raise ValueError('authorization failed')
            encoded = federation_protocol.exchange(provider, code, transaction['verifier'], settings.issuer + '/federation/callback/' + provider.id)
            connection = transaction.get('connection') or {}
            reuse_session = bool(connection.get('subject') and connection_discovery and
                                 connection.get('shell') in connection_discovery['oauth_clients'])
            identity = federation_protocol.verify(provider, encoded, transaction['nonce'], now(), reuse_session=reuse_session)
            if connection.get('subject') and connection['subject'] != identity.subject:
                raise ValueError('Source identity mismatch')
            if session_revocation and not session_revocation.source_allowed(provider.issuer, identity.subject, identity.auth_time):
                raise ValueError('Source session revoked')
        except Exception:
            # Never log authorization codes, tokens, remote bodies or personally identifying claims.
            store.record_event('federation_login', ip=client_ip(), ok=False, detail='validation_failed', now=now())
            return page('error.html', 400, message='federation.failed')
        from guduu_editions import Capability
        requirements = edition.require(Capability.IDENTITY_POLICY).registration_requirements()
        if not requirements.allow_trusted_node_login or requirements.require_phone or requirements.require_real_name or requirements.default_custody != 'node':
            raise IdentityError('IDENTITY_FEDERATION_POLICY', 'federation.failed', 403)
        if test_access:
            existing_address = federation_store.account(provider.issuer, identity.subject)
            if not existing_address or not test_access.allowed(existing_address):
                from .test_access import denied
                raise denied()
        try:
            address = federation_store.provision(provider, identity.subject, now(), display_name=identity.display_name, admission=server_access, invitation=connection.get('invitation', ''))
        except ValueError:
            if connection.get('shell') and connection.get('intent') and connection_discovery and connection['shell'] in connection_discovery['oauth_clients']:
                return redirect(connection['shell'] + '/universe#' + urlencode({'connection_failed': connection['intent']}))
            raise IdentityError('IDENTITY_FEDERATION_REGISTRATION', 'federation.failed', 403) from None
        account = store.account_by_address(address)
        if not account or account.status != 'active':
            raise IdentityError('IDENTITY_ACCOUNT_DISABLED', 'federation.failed', 403)
        continuation = transaction.get('continuation')
        resume = continuation.get('resume', '') if continuation is not None else session.get('resume', '')
        web_login = parse_qs(resume or '').get('guduu_web_login') == ['1']
        target = after_login_target(continuation)
        if web_entry and (web_login or target == web_entry):
            # Match email authentication: downstream MAS must not silently reuse
            # a different account from an existing browser session.
            target = web_entry + '#' + urlencode({'account': address})
        if connection.get('shell'):
            if not connection_discovery or connection['shell'] not in connection_discovery['oauth_clients']:
                abort(403)
            target = connection['shell'] + '/login?' + urlencode({'continue': '1', 'node': connection_discovery['origin']}) + '#' + urlencode({'account': address, 'connection': connection.get('intent', '')})
        marker = continuation.get('required_after') if continuation is not None else session.get('login_required_after')
        session.clear()
        session.permanent = True
        session.update(address=address, auth_time=now(), csrf=secrets.token_urlsafe(32),
                       federation_source=provider.id, federation_fingerprint=provider.fingerprint)
        if marker is not None:
            session['login_required_after'] = marker
        store.record_event('federation_login', subject=address, ip=client_ip(), ok=True, now=now())
        return redirect(target)

    @app.get(identity_login_path)
    def login_form():
        session["auth_mode"] = "login"
        flow, _ = submitted_flow()
        if request.args.get("fresh") == "1":
            # Explicit account selection starts a new page-local flow; an older
            # tab's pending authorization must not supply its continuation.
            flow = login_flows.encode({}, csrf_token(), now())
        return page("login.html", auth_mode="login", auth_flow=flow or new_flow())

    @app.get("/signup")
    def signup_form():
        # Presentation only: both flows verify ownership before creating/reusing an identity.
        session["auth_mode"] = "signup"
        flow, _ = submitted_flow()
        return page("login.html", auth_mode="signup", auth_flow=flow or new_flow())

    @app.post(identity_login_path)
    def login_submit():
        check_csrf()
        flow, context = submitted_flow()
        email = request.form.get("email", "")
        if test_access:
            invitation = request.form.get("test_invitation", "")
            if len(invitation) > 43:
                abort(400)
            context = {**context, "test_invitation": invitation}
            flow = login_flows.encode(context, csrf_token(), now())
        mode = "signup" if request.form.get("auth_mode") == "signup" else "login"
        session["auth_mode"] = mode
        try:
            if mode == 'signup' and '@' not in email:
                raise IdentityError('IDENTITY_EMAIL_INVALID', '郵箱格式不正確')
            service.request_code(email, client_ip(), test_invitation=context.get("test_invitation", ""), review_context=mode == 'login')
        except IdentityError as error:
            if error.code != "IDENTITY_RESEND_TOO_SOON":
                return page("login.html", error.status, message=str(error), email=email, auth_mode=mode, auth_flow=flow)
        session["pending_email"] = email.strip().lower()
        if flow:
            flow = login_flows.encode({**context, "email": email.strip().lower(), "mode": mode}, csrf_token(), now())
        return redirect(flow_url("/login/verify", flow))

    @app.get("/login/verify")
    def verify_form():
        flow, context = submitted_flow()
        email = context.get("email") if flow else session.get("pending_email")
        if not email:
            return redirect(identity_login_path)
        return page("verify.html", email=email, auth_mode=context.get("mode", session.get("auth_mode", "login")), code_resent=session.pop("code_resent", False), auth_flow=flow)

    @app.post("/login/resend")
    def resend_code():
        check_csrf()
        flow, context = submitted_flow()
        email = context.get("email") if flow else session.get("pending_email")
        mode = context.get("mode", session.get("auth_mode", "login"))
        if not email:
            return redirect("/signup" if mode == "signup" else identity_login_path)
        try:
            service.request_code(email, client_ip(), test_invitation=context.get("test_invitation", ""), review_context=mode == 'login')
        except IdentityError as error:
            return page("verify.html", error.status, email=email, auth_mode=mode, message=str(error), auth_flow=flow)
        # Post/redirect/get avoids sending again when the user refreshes.
        session["code_resent"] = True
        return redirect(flow_url("/login/verify", flow))

    @app.post("/login/verify")
    def verify_submit():
        check_csrf()
        flow, context = submitted_flow()
        email = context.get("email") if flow else session.get("pending_email")
        if not email:
            return redirect(identity_login_path)
        try:
            review_context = context.get('mode', session.get('auth_mode', 'login')) == 'login'
            account, registered = service.verify_primary_factor(email, request.form.get("code", ""), client_ip(), allow_registration=(not server_access or server_access.mode == "public" or bool(getattr(trust_management, "bootstrap", None) and email.strip().lower() == trust_management.bootstrap.email and not trust_management.bootstrap.address())), test_invitation=context.get("test_invitation", ""), review_context=review_context)
        except IdentityError as error:
            return page("verify.html", error.status, message=str(error), email=email, auth_mode=context.get("mode", session.get("auth_mode", "login")), auth_flow=flow)
        used_review = bool(review_context and review_login and review_login.matches(email.strip().lower(), account, now()))
        # A dedicated review proof is not proof of the operator's mailbox.
        context = dict(context, verified_admin_email=None if used_review else account.email)
        generation, enabled = mfa.state(account.address) if mfa else (0, False)
        if enabled:
            continuation = context if flow else {"resume": session.get("resume"), "created_at": session.get("resume_created_at"), "required_after": session.get("login_required_after"), "verified_admin_email": None if used_review else account.email}
            token, _ = mfa.challenge(account.address, csrf_token(), now(), context=continuation)
            session.pop('address', None)
            session.pop('auth_time', None)
            session['mfa_pending'] = token
            return redirect('/login/mfa', code=303)
        return complete_login(account, context, flow, generation, registered=registered)

    def complete_login(account, context, flow, generation, *, registered=False):
        if not account or account.status != 'active' or not account_allowed(account.address):
            raise IdentityError('IDENTITY_ACCOUNT_DISABLED', '該帳戶已停用', 403)
        if mfa and mfa.state(account.address)[0] != generation:
            raise IdentityError('IDENTITY_MFA_CHANGED', 'mfa.restart', 403)
        bootstrap = getattr(trust_management, 'bootstrap', None)
        if bootstrap and context.get('verified_admin_email'):
            bootstrap.claim(account.address, context['verified_admin_email'], now())
        resume = context.get("resume", "") if flow else session.get("resume", "")
        web_login = parse_qs(resume or "").get("guduu_web_login") == ["1"]
        target = after_login_target(context if flow else None)
        # For the web client, bind the verified identity to a fresh downstream
        # PKCE attempt before MAS can reuse another tab's SSO account. Other
        # clients retain their original validated OAuth continuation.
        if web_login and web_entry:
            target = web_entry
        if web_entry and target == web_entry:
            # Public identity hint, not a credential. The client must complete
            # PKCE and compare the authoritative whoami before opening a space.
            target += "#" + urlencode({"account": account.address})
        if session.get("passkey_manage") and not resume:
            target = "/account/passkeys"
        login_required_after = context.get("required_after") if flow else session.get("login_required_after")
        session.clear()
        if login_required_after is not None:
            session["login_required_after"] = login_required_after
        session.permanent = True
        session["address"] = account.address
        session["auth_time"] = now()
        session["csrf"] = secrets.token_urlsafe(32)
        session['mfa_generation'] = generation
        if not registered:
            store.record_event('login', subject=account.address, ip=client_ip(), ok=True, now=now())
        return redirect(target)

    @app.route('/login/mfa', methods=['GET', 'POST'])
    def verify_second_factor():
        token = session.get('mfa_pending')
        if not mfa or not token:
            return redirect(identity_login_path)
        if request.method == 'POST':
            check_csrf()
            if not hmac.compare_digest(request.form.get('challenge', '').encode(), token.encode()):
                raise IdentityError('IDENTITY_MFA_CHANGED', 'mfa.restart', 400)
            try:
                address, generation, context = mfa.verify(token, csrf_token(), request.form.get('code', '').strip(), now())
                return complete_login(store.account_by_address(address), context, True, generation)
            except IdentityError as error:
                expired = not mfa.login_pending(token, csrf_token(), now())
                return page('mfa_verify.html', error.status, message=None if expired else str(error), challenge=token, expired=expired)
        return page('mfa_verify.html', challenge=token, expired=not mfa.login_pending(token, csrf_token(), now()))

    def social_primary(account, context):
        if not account or account.status != 'active' or not account_allowed(account.address):
            raise IdentityError('IDENTITY_ACCOUNT_DISABLED', '該帳戶已停用', 403)
        generation, enabled = mfa.state(account.address) if mfa else (0, False)
        if enabled:
            token, _ = mfa.challenge(account.address, csrf_token(), now(), context=context)
            session.pop('address', None)
            session.pop('auth_time', None)
            session['mfa_pending'] = token
            return redirect('/login/mfa', code=303)
        return complete_login(account, context, True, generation)

    @app.get("/passkeys/capabilities")
    def passkey_capabilities():
        return jsonify(enabled=bool(passkey_origin and request.host_url.rstrip("/") == passkey_origin.rstrip("/")))

    if passkey_origin:
        from .passkeys_web import mount as mount_passkeys
        mount_passkeys(app, engine, settings, passkey_origin, current_address=current_address,
            check_csrf=check_csrf, csrf_token=csrf_token, page=page, now=now, store=store,
            submitted_flow=submitted_flow, complete_primary=social_primary, federation_store=federation_store,
            login_path=identity_login_path)

    if social_login:
        from .social_web import mount as mount_social
        def social_registration():
            requirements = service._requirements()
            return not test_access and (not server_access or server_access.mode == 'public') and requirements.require_email and not requirements.require_phone and not requirements.require_real_name and requirements.default_custody == 'node'
        if social_admin:
            from .social_admin import mount as mount_social_admin
            mount_social_admin(app, social_login, social_admin, store, now, csrf_token)
        mount_social(app, social_login, current_address=current_address, csrf_token=csrf_token, check_csrf=check_csrf,
            page=page, now=now, store=store, operators=trust_management.operators if trust_management else frozenset(),
            federation_store=federation_store, submitted_flow=submitted_flow, complete_primary=social_primary,
            registration_allowed=social_registration, operator_check=(lambda address: trust_management.can_operate(address, federation_store)) if trust_management else None)

    def mfa_owner():
        address = current_address()
        if not mfa_enrollment or not mfa or not address or (federation_store and federation_store.is_external(address)):
            raise IdentityError('IDENTITY_MFA_UNAVAILABLE', 'mfa.unavailable', 403)
        return store.account_by_address(address)

    @app.get('/account/mfa')
    def mfa_settings():
        if mfa_enrollment and current_address() is None:
            flow = login_flows.encode({'return_to': '/account/mfa'}, csrf_token(), now())
            return redirect(flow_url(identity_login_path, flow))
        owner = mfa_owner()
        return page('mfa_settings.html', enabled=mfa.state(owner.address)[1], email=owner.email)

    @app.get('/account/mfa/success')
    def mfa_success():
        owner = mfa_owner()
        if not mfa.state(owner.address)[1]:
            return redirect('/account/mfa', code=303)
        return page('mfa_success.html', email=owner.email)

    @app.get('/account/mfa/disable')
    def mfa_disable_form():
        owner = mfa_owner()
        if not mfa.state(owner.address)[1]:
            return redirect('/account/mfa', code=303)
        return page('mfa_settings.html', enabled=True, closing=True, email=owner.email)

    @app.post('/account/mfa/code')
    def mfa_email_code():
        check_csrf()
        owner = mfa_owner()
        service.request_code(owner.email, client_ip())
        return page('mfa_settings.html', enabled=mfa.state(owner.address)[1], email=owner.email, sent=True, closing=mfa.state(owner.address)[1])

    @app.post('/account/mfa/enroll')
    def mfa_enroll():
        check_csrf()
        owner = mfa_owner()
        primary, _ = service.verify_primary_factor(owner.email, request.form.get('email_code', ''), client_ip())
        if primary.address != owner.address or current_address() != owner.address:
            raise IdentityError('IDENTITY_MFA_CHANGED', 'mfa.restart', 403)
        token, payload = mfa.challenge(owner.address, csrf_token(), now(), purpose='enroll')
        session['mfa_enrollment'] = token
        return page('mfa_enroll.html', secret=payload['secret'], codes=payload['codes'], email=owner.email, challenge=token)

    @app.post('/account/mfa/confirm')
    def mfa_confirm():
        check_csrf()
        owner = mfa_owner()
        if request.form.get('saved') != 'yes':
            raise IdentityError('IDENTITY_MFA_SAVE_REQUIRED', 'mfa.saveRequired', 400)
        token = session.get('mfa_enrollment', '')
        if not token or not hmac.compare_digest(request.form.get('challenge', '').encode(), token.encode()):
            raise IdentityError('IDENTITY_MFA_CHANGED', 'mfa.restart', 400)
        try:
            _, generation, _ = mfa.verify(token, csrf_token(), request.form.get('code', '').strip(), now(), purpose='enroll', address=owner.address)
        except IdentityError as error:
            payload = mfa.enrollment(token, csrf_token(), owner.address, now())
            return page('mfa_enroll.html', error.status, message=str(error), secret=payload['secret'], codes=payload['codes'], email=owner.email, challenge=token)
        session['mfa_generation'] = generation
        session.pop('mfa_enrollment', None)
        store.record_event('mfa_enabled', subject=owner.address, ok=True, now=now())
        return redirect('/account/mfa/success', code=303)

    @app.post('/account/mfa/recovery-download')
    def mfa_recovery_download():
        check_csrf()
        owner = mfa_owner()
        token = session.get('mfa_enrollment', '')
        if not token or not hmac.compare_digest(request.form.get('challenge', '').encode(), token.encode()):
            raise IdentityError('IDENTITY_MFA_CHANGED', 'mfa.restart', 400)
        payload = mfa.enrollment(token, csrf_token(), owner.address, now())
        response = app.response_class('GuDuu · ' + owner.email + '\n' + settings.issuer + '\n' + '\n'.join(payload['codes']) + '\n', mimetype='text/plain')
        response.headers['Content-Disposition'] = 'attachment; filename="guduu-two-step-recovery.txt"'
        return response

    @app.post('/account/mfa/cancel')
    def mfa_cancel():
        check_csrf()
        owner = mfa_owner()
        mfa.cancel_enrollment(session.pop('mfa_enrollment', ''), owner.address)
        return redirect('/account/mfa', code=303)

    @app.post('/account/mfa/disable')
    def mfa_disable():
        check_csrf()
        owner = mfa_owner()
        primary, _ = service.verify_primary_factor(owner.email, request.form.get('email_code', ''), client_ip())
        if primary.address != owner.address or current_address() != owner.address:
            raise IdentityError('IDENTITY_MFA_CHANGED', 'mfa.restart', 403)
        generation = mfa.disable(owner.address, session.get('mfa_generation'), request.form.get('code', '').strip(), now())
        session['mfa_generation'] = generation
        store.record_event('mfa_disabled', subject=owner.address, ok=True, now=now())
        return redirect('/account/mfa', code=303)

    @app.get("/")
    def home():
        address = current_address()
        if address is None:
            return redirect(identity_login_path)
        account = store.account_by_address(address)
        return page("account.html", account=account, mfa_available=bool(mfa_enrollment and not (federation_store and federation_store.is_external(address))), organizations_enabled=organization_service is not None, revocation_enabled=bool(session_revocation and not federation_store.is_external(address)), node_operator=bool(trust_management and address in trust_management.operators and not federation_store.is_external(address)), admin_setup_available=bool(getattr(trust_management, "bootstrap", None)))

    @app.post('/federation/revocations/<provider_id>')
    def receive_revocation(provider_id):
        provider = federation.provider(provider_id)
        if not session_revocation or provider is None:
            return jsonify(error='unavailable'), 404
        try:
            data = request.get_json()
            if not isinstance(data, dict) or set(data) != {'event'}:
                raise ValueError('Invalid request')
            state = session_revocation.receive(data['event'], provider, now())
        except Exception:
            return jsonify(error='invalid_revocation'), 400
        return jsonify(state=state)

    @app.post('/logout-all')
    def logout_all():
        address = current_address()
        check_csrf()
        if not session_revocation or address is None or federation_store.is_external(address):
            return page('error.html', 403, message='federation.failed')
        if now() - session.get('auth_time', 0) > 300:
            return page('error.html', 403, message='請重新驗證帳號後再退出所有節點')
        operation = session_revocation.revoke(address, now())
        session.clear()
        session['revocation_receipt'] = {'operation': operation, 'created_at': now()}
        return redirect('/logout-all/status', code=303)

    @app.get('/logout-all/status')
    def revocation_status():
        receipt = session.get('revocation_receipt')
        if (not session_revocation or not isinstance(receipt, dict) or
                type(receipt.get('created_at')) is not int or not 0 <= now() - receipt['created_at'] <= 3600):
            return page('error.html', 403, message='federation.failed')
        status = session_revocation.receipt(receipt.get('operation'))
        if status is None:
            return page('error.html', 404, message='federation.failed')
        return page('revocation_pending.html', operation=receipt['operation'], progress=status)

    @app.post("/logout")
    def logout():
        check_csrf()
        try:
            address = current_address()
            if address is not None:
                store.record_event('logout', subject=address, ok=True, now=now())
        except Exception:
            # Logging availability must never prevent discarding this session.
            app.logger.warning('SECURITY_LOGOUT_RECORD_UNAVAILABLE')
        finally:
            session.clear()
        return redirect(identity_login_path)

    from .security_history import blueprint as security_blueprint
    app.register_blueprint(security_blueprint(engine, current_address=current_address, page=page))

    # Explicit host assembly only: existing deployments retain their current routes.

    if identity_static_path != "/static":
        app.add_url_rule("/static/<path:filename>", "legacy_static", app.send_static_file)
    if identity_login_path != "/login":
        # Legacy identity hosts and in-flight forms remain usable. The single
        # origin gateway leaves /login with the SPA instead of forwarding it.
        app.add_url_rule('/login', 'legacy_login_form', login_form, methods=['GET'])
        app.add_url_rule('/login', 'legacy_login_submit', login_submit, methods=['POST'])
    return app
