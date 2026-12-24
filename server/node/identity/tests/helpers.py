# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""測試夾具：內存 SQLite、可控時鐘、捕獲驗證碼的投遞實現、完整 OIDC 客戶端流程。"""

from __future__ import annotations

import base64
import hashlib
import os
import re
import secrets
from dataclasses import dataclass, field
from typing import Optional
from urllib.parse import parse_qs, urlencode, urlsplit

from cryptography.hazmat.primitives.asymmetric import rsa
from sqlalchemy import create_engine
from sqlalchemy.pool import StaticPool

from guduu_editions import Capability, EditionAssembly, RegistrationRequirements
from guduu_node_identity import IdentitySettings, create_app, install_schema
from guduu_node_identity.settings import ClientRegistration

ISSUER = "https://id.node.example"
CLIENT_ID = "mas"
CLIENT_SECRET = "s" * 40
REDIRECT_URI = "https://mas.node.example/upstream/callback/01J"
SIGNING_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)


class Clock:
    def __init__(self, start: float = 1_800_000_000.0) -> None:
        self.now = start

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


@dataclass
class Policy:
    requirements: RegistrationRequirements = field(
        default_factory=lambda: RegistrationRequirements(
            require_email=True,
            require_phone=False,
            require_real_name=False,
            login_factors=frozenset({"email_code"}),
            default_custody="node",
        )
    )

    def registration_requirements(self) -> RegistrationRequirements:
        return self.requirements


class Mailbox:
    def __init__(self) -> None:
        self.sent: list[tuple[str, str, str]] = []
        self.fail = False

    def send_verification(self, channel, to, code, purpose) -> None:
        if self.fail:
            raise RuntimeError("smtp down")
        self.sent.append((to, code, purpose))

    def last_code(self, to: str) -> str:
        return [code for addr, code, _ in self.sent if addr == to][-1]


def make_settings(**overrides) -> IdentitySettings:
    values = dict(
        issuer=ISSUER,
        server_name="node.example",
        master_key=os.urandom(32),
        master_key_version=1,
        signing_key=SIGNING_KEY,
        client=ClientRegistration(CLIENT_ID, hashlib.sha256(CLIENT_SECRET.encode()).digest(), (REDIRECT_URI,)),
    )
    values.update(overrides)
    return IdentitySettings(**values)


class Harness:
    def __init__(self, *, policy: Optional[Policy] = None, edition: Optional[EditionAssembly] = None, web_client_url: Optional[str] = None, web_node_origin: Optional[str] = None) -> None:
        self.clock = Clock()
        self.mailbox = Mailbox()
        self.policy = policy or Policy()
        self.engine = create_engine(
            "sqlite+pysqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False}
        )
        install_schema(self.engine)
        if edition is None:
            edition = EditionAssembly(
                "global", {Capability.IDENTITY_POLICY: self.policy, Capability.MESSAGE_DELIVERY: self.mailbox}
            )
        self.settings = make_settings(web_client_url=web_client_url)
        self.app = create_app(self.settings, self.engine, edition, clock=self.clock, web_node_origin=web_node_origin)
        self.client = self.app.test_client()

    # ── HTTP ────────────────────────────────────────────────────────

    def get(self, path: str, **kwargs):
        return self.client.get(path, base_url=ISSUER, **kwargs)

    def post(self, path: str, **kwargs):
        return self.client.post(path, base_url=ISSUER, **kwargs)

    def csrf(self, path: str = "/login") -> str:
        html = self.get(path).get_data(as_text=True)
        return re.search(r'name="csrf" value="([^"]+)"', html).group(1)

    # ── OIDC 客戶端 ─────────────────────────────────────────────────

    @staticmethod
    def pkce() -> tuple[str, str]:
        verifier = secrets.token_urlsafe(48)
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
        return verifier, challenge

    def authorize_url(self, challenge: str, *, state: str = "st", nonce: str = "nc", **extra) -> str:
        params = dict(
            response_type="code",
            client_id=CLIENT_ID,
            redirect_uri=REDIRECT_URI,
            scope="openid profile email",
            state=state,
            nonce=nonce,
            code_challenge=challenge,
            code_challenge_method="S256",
        )
        params.update(extra)
        return "/oauth2/authorize?" + urlencode({k: v for k, v in params.items() if v is not None})

    def login(self, email: str) -> None:
        token = self.csrf()
        response = self.post("/login", data={"email": email, "csrf": token})
        assert response.status_code == 302, response.get_data(as_text=True)
        response = self.post("/login/verify", data={"code": self.mailbox.last_code(email.lower()), "csrf": token})
        assert response.status_code == 302, response.get_data(as_text=True)
        self.last_redirect = response.headers["Location"]

    def authorize_code(self, email: str, **extra) -> tuple[str, str, dict]:
        """走完整瀏覽器流程，返回 (授權碼, code_verifier, 回調查詢參數)。"""
        verifier, challenge = self.pkce()
        response = self.get(self.authorize_url(challenge, **extra))
        if response.status_code == 302 and urlsplit(response.headers["Location"]).path == "/login":
            self.login(email)
            response = self.get(self.last_redirect)
        assert response.status_code == 302, response.get_data(as_text=True)
        location = urlsplit(response.headers["Location"])
        assert f"{location.scheme}://{location.netloc}{location.path}" == REDIRECT_URI
        query = {k: v[0] for k, v in parse_qs(location.query).items()}
        return query.get("code", ""), verifier, query

    def exchange(self, code: str, verifier: str, *, secret: str = CLIENT_SECRET):
        basic = base64.b64encode(f"{CLIENT_ID}:{secret}".encode()).decode()
        return self.post(
            "/oauth2/token",
            data=dict(grant_type="authorization_code", code=code, redirect_uri=REDIRECT_URI, code_verifier=verifier),
            headers={"Authorization": f"Basic {basic}"},
        )
