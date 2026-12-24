# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Encrypted, browser-bound per-page continuation; never an authentication proof."""
from __future__ import annotations

import base64
import hashlib
import hmac
import json

from cryptography.fernet import Fernet, InvalidToken

from .service import IdentityError


class LoginFlows:
    def __init__(self, secret: bytes):
        key = hmac.digest(secret, b"guduu.identity.login-flow.v1", "sha256")
        self.cipher = Fernet(base64.urlsafe_b64encode(key))

    def encode(self, context: dict, csrf: str, now: int) -> str:
        body = {**context, "binding": hashlib.sha256(csrf.encode()).hexdigest()}
        return self.cipher.encrypt_at_time(json.dumps(body, separators=(",", ":")).encode(), now).decode()

    def decode(self, value: str, csrf: str, now: int) -> dict:
        try:
            if not value or len(value) > 12000:
                raise ValueError()
            body = json.loads(self.cipher.decrypt_at_time(value.encode(), ttl=1800, current_time=now))
            if not isinstance(body, dict) or not hmac.compare_digest(body.pop("binding", ""), hashlib.sha256(csrf.encode()).hexdigest()):
                raise ValueError()
            return body
        except (ValueError, TypeError, InvalidToken, UnicodeError):
            raise IdentityError("IDENTITY_LOGIN_FLOW", "頁面已過期，請重試", 400) from None
