# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""OIDC provider for local MAS and operator-registered trusted-node confidential clients, using authorization codes with mandatory S256 PKCE."""

from __future__ import annotations

import hashlib
import hmac
import secrets
import time
from typing import Callable, Optional

from authlib.integrations.flask_oauth2 import AuthorizationServer, ResourceProtector
from flask import g
from authlib.oauth2.rfc6749 import grants
from authlib.oauth2.rfc6750 import BearerTokenValidator
from authlib.oauth2.rfc7636 import CodeChallenge
from authlib.oidc.core import UserInfo
from authlib.oidc.core.grants import OpenIDCode
from joserfc.jwk import RSAKey

from .settings import ClientRegistration, IdentitySettings
from .store import IdentityStore, StoredCode

SUPPORTED_SCOPES = ("openid", "profile", "email")
AUTHORIZATION_CODE_TTL = 120
ACCESS_TOKEN_TTL = 300
ID_TOKEN_TTL = 300
ID_TOKEN_ALG = "RS256"


def _hash(key: bytes, value: str) -> str:
    return hmac.new(key, value.encode("utf-8"), hashlib.sha256).hexdigest()


class RegisteredClient:
    """Authlib client model; configuration is supplied by operators, with no dynamic registration."""

    id_token_signed_response_alg = ID_TOKEN_ALG

    def __init__(self, registration: ClientRegistration, *, external=False) -> None:
        self._registration = registration
        self.external = external

    def get_client_id(self) -> str:
        return self._registration.client_id

    def get_default_redirect_uri(self) -> str:
        return self._registration.redirect_uris[0]

    def get_allowed_scope(self, scope: str) -> str:
        requested = (scope or "").split()
        return " ".join(s for s in requested if s in (("openid", "profile") if self.external and not getattr(self._registration, "allow_email_scope", False) else SUPPORTED_SCOPES))

    def check_redirect_uri(self, redirect_uri: str) -> bool:
        return redirect_uri in self._registration.redirect_uris

    def check_client_secret(self, client_secret: str) -> bool:
        if not isinstance(client_secret, str):
            return False
        digest = hashlib.sha256(client_secret.encode("utf-8")).digest()
        return hmac.compare_digest(digest, self._registration.client_secret_sha256)

    def check_endpoint_auth_method(self, method: str, endpoint: str) -> bool:
        return endpoint == "token" and method in ("client_secret_basic", "client_secret_post")

    def check_response_type(self, response_type: str) -> bool:
        return response_type == "code"

    def check_grant_type(self, grant_type: str) -> bool:
        return grant_type == "authorization_code"


class _StoredAccessToken:
    def __init__(
        self, client_id: str, address: str, scope: str, expires_at: int, revoked: bool, clock: Callable[[], float]
    ) -> None:
        self._clock = clock
        self.client_id = client_id
        self.address = address
        self.scope = scope
        self.expires_at = expires_at
        self.revoked = revoked

    def check_client(self, client) -> bool:
        return client.get_client_id() == self.client_id

    def get_scope(self) -> str:
        return self.scope

    def get_expires_in(self) -> int:
        return max(0, self.expires_at - int(self._clock()))

    def is_expired(self) -> bool:
        return self.expires_at <= int(self._clock())

    def is_revoked(self) -> bool:
        return self.revoked


def build_oidc(
    app,
    settings: IdentitySettings,
    store: IdentityStore,
    user_info: Callable[[str, str], Optional[UserInfo]],
    clock: Callable[[], float] = time.time,
    *, federation_clients=(), external_account=None, account_allowed=None, signing_rotation=None, session_revocation=None,
):
    """Return (AuthorizationServer, ResourceProtector, public JWKS)."""
    clients = {settings.client.client_id: RegisteredClient(settings.client)}
    clients.update({c.client_id: RegisteredClient(c, external=True) for c in federation_clients})
    token_key = settings.token_hmac_key
    jwk = RSAKey.import_key(settings.signing_key)
    kid = jwk.thumbprint()
    public_jwks = {"keys": [{**jwk.as_dict(private=False), "kid": kid, "use": "sig", "alg": ID_TOKEN_ALG}]}

    if signing_rotation:
        @app.before_request
        def prepare_signing_key():
            # Pin one snapshot throughout a request, including header and signature.
            g.guduu_signing_key = signing_rotation.snapshot(int(clock()))[0]

    def query_client(client_id: str):
        return clients.get(client_id)

    def save_token(token: dict, request) -> None:
        now = int(clock())
        store.put_access_token(
            _hash(token_key, token["access_token"]),
            request.client.get_client_id(),
            request.user,
            token.get("scope", ""),
            now,
            now + int(token.get("expires_in", ACCESS_TOKEN_TTL)),
        )

    class AuthorizationCodeGrant(grants.AuthorizationCodeGrant):
        TOKEN_ENDPOINT_AUTH_METHODS = ["client_secret_basic", "client_secret_post"]

        def save_authorization_code(self, code: str, request) -> None:
            payload = request.payload.data
            auth_time = int(getattr(g, "guduu_auth_time", 0) or clock())
            store.put_oauth_code(
                StoredCode(
                    code_hash=_hash(token_key, code),
                    client_id=request.client.get_client_id(),
                    address=request.user,
                    redirect_uri=request.payload.redirect_uri,
                    scope=request.client.get_allowed_scope(request.payload.scope),
                    nonce=payload.get("nonce"),
                    auth_time=auth_time,
                    code_challenge=payload["code_challenge"],
                    code_challenge_method=payload["code_challenge_method"],
                ),
                int(clock()) + AUTHORIZATION_CODE_TTL,
            )

        def query_authorization_code(self, code: str, client):
            # Querying atomically claims the code: each authorization code can be redeemed only once.
            return store.claim_oauth_code(_hash(token_key, code), client.get_client_id(), int(clock()))

        def delete_authorization_code(self, authorization_code) -> None:
            return None  # Already marked used in query_authorization_code

        def authenticate_user(self, authorization_code: StoredCode):
            account = store.account_by_address(authorization_code.address)
            if account is None or account.status != "active" or (account_allowed and not account_allowed(account.address)):
                return None
            if session_revocation and not session_revocation.allowed(account.address, authorization_code.auth_time):
                return None
            if authorization_code.client_id != settings.client.client_id and external_account and external_account(account.address):
                return None
            return account.address

    class GuDuuOpenIDCode(OpenIDCode):
        def exists_nonce(self, nonce: str, request) -> bool:
            return False  # Authorization codes are single-use; MAS verifies the nonce

        def resolve_client_private_key(self, client_model):
            return g.guduu_signing_key if signing_rotation else jwk

        def get_client_algorithm(self, client_model) -> str:
            return ID_TOKEN_ALG

        def get_encode_header(self, client_model) -> dict:
            return {"alg": ID_TOKEN_ALG, "kid": g.guduu_signing_key.thumbprint() if signing_rotation else kid}

        def get_client_claims(self, client_model) -> dict:
            now = int(clock())
            return {"iss": settings.issuer, "aud": [client_model.get_client_id()], "iat": now, "exp": now + ID_TOKEN_TTL}

        def generate_user_info(self, user: str, scope: str) -> UserInfo:
            info = user_info(user, scope)
            if info is None:
                raise RuntimeError("用戶不存在")
            return info

    class S256Only(CodeChallenge):
        SUPPORTED_CODE_CHALLENGE_METHOD = ["S256"]

    server = AuthorizationServer(app, query_client=query_client, save_token=save_token)
    server.register_grant(AuthorizationCodeGrant, [GuDuuOpenIDCode(require_nonce=False), S256Only(required=True)])
    server.register_token_generator(
        "default",
        lambda client, grant_type, user, scope, expires_in=None, include_refresh_token=False: {
            "token_type": "Bearer",
            "access_token": secrets.token_urlsafe(32),
            "expires_in": ACCESS_TOKEN_TTL,
            "scope": client.get_allowed_scope(scope),
        },
    )

    class TokenValidator(BearerTokenValidator):
        def authenticate_token(self, token_string: str):
            stored = store.access_token(_hash(token_key, token_string))
            if stored is None or query_client(stored.client_id) is None:
                return None
            return _StoredAccessToken(
                stored.client_id, stored.address, stored.scope, stored.expires_at, stored.revoked, clock
            )

    protector = ResourceProtector()
    protector.register_token_validator(TokenValidator())
    return server, protector, public_jwks
