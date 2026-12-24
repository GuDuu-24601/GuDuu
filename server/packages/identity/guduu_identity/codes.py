# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Email verification codes: store only HMAC digests; plaintext is used only for the current delivery. The node service handles persistence and rate limits."""

from __future__ import annotations

import hashlib
import hmac
import re
import secrets
from typing import Literal

Purpose = Literal["register", "login"]
PURPOSES = frozenset({"register", "login"})
CODE_DIGITS = 6
CODE_TTL_SECONDS = 10 * 60
MAX_VERIFY_ATTEMPTS = 5
HMAC_KEY_MIN_BYTES = 32

_EMAIL_RE = re.compile(r"^[^@\s]{1,64}@[^@\s]+\.[^@\s]+$")
_CODE_RE = re.compile(r"^[0-9]{6}$")


class CodeError(ValueError):
    pass


def normalize_email(value: str) -> str:
    email = (value or "").strip().lower()
    if len(email) > 254 or not _EMAIL_RE.fullmatch(email):
        raise CodeError("郵箱格式不正確")
    return email


def _check(hmac_key: bytes, purpose: str) -> None:
    if len(hmac_key) < HMAC_KEY_MIN_BYTES:
        raise CodeError("驗證碼 HMAC 密鑰長度不足")
    if purpose not in PURPOSES:
        raise CodeError("驗證碼用途不合法")


def challenge_key(hmac_key: bytes, purpose: Purpose, email: str) -> str:
    """Irreversible key for purpose + email; the database does not store the plaintext email-to-code mapping."""
    _check(hmac_key, purpose)
    message = f"challenge\0{purpose}\0{normalize_email(email)}".encode("utf-8")
    return hmac.new(hmac_key, message, hashlib.sha256).hexdigest()


def generate_code() -> str:
    return f"{secrets.randbelow(10 ** CODE_DIGITS):0{CODE_DIGITS}d}"


def code_digest(hmac_key: bytes, challenge: str, code: str) -> str:
    if len(hmac_key) < HMAC_KEY_MIN_BYTES:
        raise CodeError("驗證碼 HMAC 密鑰長度不足")
    message = f"code\0{challenge}\0{code}".encode("utf-8")
    return hmac.new(hmac_key, message, hashlib.sha256).hexdigest()


def code_matches(hmac_key: bytes, challenge: str, code: str, stored_digest: str) -> bool:
    if not isinstance(code, str) or not _CODE_RE.fullmatch(code):
        return False
    return hmac.compare_digest(code_digest(hmac_key, challenge, code), stored_digest)
