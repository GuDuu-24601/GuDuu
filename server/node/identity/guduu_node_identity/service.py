# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Email-code sign-in (first sign-in registers an account). Registration requirements come from the edition IdentityPolicy and fail closed when unmet."""

from __future__ import annotations

import logging
import hmac
import time
from typing import Callable, Optional

from guduu_editions import Capability, CapabilityNotConfigured, EditionAssembly
from guduu_identity import (
    CodeError,
    CustodialKeyring,
    IdentityDocument,
    challenge_key,
    code_digest,
    generate_account_key,
    generate_code,
    normalize_email,
)
from guduu_identity.codes import CODE_TTL_SECONDS, MAX_VERIFY_ATTEMPTS

from .settings import IdentitySettings
from .store import Account, EmailTaken, IdentityStore

logger = logging.getLogger("guduu.identity")

RESEND_COOLDOWN_SECONDS = 60
MAX_SENDS_PER_EMAIL_PER_HOUR = 5
MAX_SENDS_PER_IP_PER_HOUR = 20
MAX_VERIFIES_PER_IP_PER_10_MIN = 30
_PURPOSE = "login"


class IdentityError(RuntimeError):
    def __init__(self, code: str, message: str, status: int = 400) -> None:
        super().__init__(message)
        self.code = code
        self.status = status


class IdentityService:
    def __init__(
        self,
        settings: IdentitySettings,
        store: IdentityStore,
        edition: EditionAssembly,
        clock: Callable[[], float] = time.time,
        *, test_access=None, review_login=None, review_allowed=None,
    ) -> None:
        self._settings = settings
        self._store = store
        self._edition = edition
        self._clock = clock
        self.test_access = test_access
        self.review_login = review_login
        self.review_allowed = review_allowed or (lambda account: True)
        self._keyring = CustodialKeyring(settings.master_key, settings.master_key_version)
        self._hmac_key = settings.code_hmac_key
        from .mfa import Mfa, installed
        self.mfa = Mfa(store._engine, settings) if installed(store._engine) else None

    def _now(self) -> int:
        return int(self._clock())

    def _require(self, capability: Capability):
        try:
            return self._edition.require(capability)
        except CapabilityNotConfigured:
            raise IdentityError("IDENTITY_NOT_CONFIGURED", "本節點尚未配置登錄所需的服務", 503) from None

    def _requirements(self):
        requirements = self._require(Capability.IDENTITY_POLICY).registration_requirements()
        if "email_code" not in requirements.login_factors:
            raise IdentityError("IDENTITY_FACTOR_DISABLED", "本節點未開放郵箱驗證碼登錄", 403)
        return requirements

    def _limit(self, key: str, window: int, limit: int, now: int) -> None:
        if self._store.hit_rate(key, window, now) > limit:
            raise IdentityError("IDENTITY_RATE_LIMITED", "操作過於頻繁，請稍後再試", 429)

    def _login_identifier(self, value: str):
        value = value.strip() if isinstance(value, str) else ''
        numeric = value.isascii() and value.isdigit() and 2 <= len(value) <= 12 and not value.startswith("0")
        if numeric:
            account = self._store.account_by_number(value)
            # Binding changes invalidate the old challenge. Never expose the mailbox.
            binding = f"number:{value}:{account.address}:{account.email}" if account else f"number:{value}:unknown"
            return account.email if account else None, binding, account, True
        try:
            normalized = normalize_email(value)
        except CodeError:
            raise IdentityError('IDENTITY_IDENTIFIER_INVALID', 'auth.identifierInvalid') from None
        return normalized, normalized, None, False

    def _review(self, normalized, numeric, enabled, now):
        if not enabled or numeric or not self.review_login:
            return None
        account = self._store.account_by_email(normalized)
        if self.review_login.matches(normalized, account, now) and self.review_allowed(account):
            return self.review_login
        return None

    def request_code(self, email: str, client_ip: str, *, test_invitation: str = "", review_context: bool = False) -> None:
        """Send a sign-in code only after private-node admission preflight."""
        self._requirements()
        delivery = self._require(Capability.MESSAGE_DELIVERY)
        now = self._now()
        self._limit(f"send-ip|{client_ip}", 3600, MAX_SENDS_PER_IP_PER_HOUR, now)
        normalized, binding, _, numeric = self._login_identifier(email)
        if numeric:
            self._limit(f"send-number|{email.strip()}", 3600, MAX_SENDS_PER_EMAIL_PER_HOUR, now)
        if normalized:
            self._limit(f"send-email|{normalized}", 3600, MAX_SENDS_PER_EMAIL_PER_HOUR, now)
        if self.test_access and normalized is not None:
            self.test_access.check_before_send(
                normalized, self._store.account_by_email(normalized), test_invitation, now)
        challenge = hmac.digest(self._hmac_key, ("number-login\0" + binding).encode(), "sha256").hex() if numeric else challenge_key(self._hmac_key, _PURPOSE, binding)
        review = self._review(normalized, numeric, review_context, now)
        if review:
            challenge = review.challenge(self._hmac_key)
        last = self._store.pending_code_created_at(challenge, now)
        if last is not None and now - last < RESEND_COOLDOWN_SECONDS:
            raise IdentityError("IDENTITY_RESEND_TOO_SOON", "驗證碼已發送，請稍後再試", 429)
        code = generate_code() if not review else None
        digest = review.digest if review else code_digest(self._hmac_key, challenge, code)
        self._store.put_code(challenge, digest, now, min(now + CODE_TTL_SECONDS, review.expires_at) if review else now + CODE_TTL_SECONDS)
        if review:
            self._store.record_event('review_code_request', subject=review.address, ip=client_ip, ok=True, now=now)
            return
        if normalized is None:
            return  # Same response for unknown, disabled and unbound numbers.
        try:
            delivery.send_verification("email", normalized, code, _PURPOSE)
        except Exception:
            self._store.discard_code(challenge, digest)
            self._store.record_event("code_send", ip=client_ip, ok=False, detail="delivery_failed", now=now)
            logger.warning("驗證碼投遞失敗")
            raise IdentityError("IDENTITY_DELIVERY_FAILED", "驗證碼發送失敗，請稍後再試", 502) from None
        self._store.record_event("code_send", ip=client_ip, ok=True, now=now)

    def verify_code(self, email: str, code: str, client_ip: str) -> Account:
        account, registered = self.verify_primary_factor(email, code, client_ip)
        if self.mfa and self.mfa.state(account.address)[1]:
            raise IdentityError("IDENTITY_MFA_REQUIRED", "mfa.required", 403)
        return account if registered else self._login(account, client_ip, self._now())

    def verify_primary_factor(self, email: str, code: str, client_ip: str, *, allow_registration: bool = True, source_authentication: bool = False, test_invitation: str = "", review_context: bool = False) -> tuple[Account, bool]:
        """Verify only the email factor; return the account and whether it was just registered, without creating a session or recording a successful login."""
        requirements = self._requirements()
        now = self._now()
        self._limit(f"verify-ip|{client_ip}", 600, MAX_VERIFIES_PER_IP_PER_10_MIN, now)
        normalized, binding, numbered_account, numeric = self._login_identifier(email)
        challenge = hmac.digest(self._hmac_key, ("number-login\0" + binding).encode(), "sha256").hex() if numeric else challenge_key(self._hmac_key, _PURPOSE, binding)
        review = self._review(normalized, numeric, review_context and not source_authentication, now)
        if review:
            challenge = review.challenge(self._hmac_key)
            # Account-wide budget prevents distributed guessing and survives resends.
            self._limit('review-verify|' + review.address, 900, 10, now)
            self._limit('review-total|' + review.address + '|' + review.generation, 14 * 86400, 30, now)
        submitted = code if isinstance(code, str) and len(code) == 6 and code.isdigit() else "------"
        digest = code_digest(self._hmac_key, challenge, submitted)
        if review and not hmac.compare_digest(digest, review.digest):
            # A digest-only rotation must also invalidate outstanding old challenges.
            digest = code_digest(self._hmac_key, challenge, 'invalid-review-proof')
        if not self._store.consume_code(challenge, digest, now, MAX_VERIFY_ATTEMPTS):
            self._store.record_event("code_verify", ip=client_ip, ok=False, now=now)
            raise IdentityError("IDENTITY_CODE_INVALID", "驗證碼錯誤或已過期", 400)

        if review and not self._review(normalized, numeric, True, self._now()):
            raise IdentityError('IDENTITY_CODE_INVALID', '驗證碼錯誤或已過期', 400)

        if numeric:
            current = self._store.account_by_number(email.strip())
            if not numbered_account or current != numbered_account:
                raise IdentityError("IDENTITY_CODE_INVALID", "驗證碼錯誤或已過期", 400)
            if self.test_access:
                if not self.test_access.allowed(current.address):
                    self.test_access.limit_reusable_attempt(test_invitation, now)
                self.test_access.accept_existing(current, test_invitation, now)
            return current, False
        existing = self._store.account_by_email(normalized)
        if existing is not None:
            if existing.status != "active":
                raise IdentityError("IDENTITY_ACCOUNT_DISABLED", "該帳戶已停用", 403)
            if review:
                if not review.matches(normalized, existing, self._now()):
                    raise IdentityError('IDENTITY_CODE_INVALID', '驗證碼錯誤或已過期', 400)
                self._store.record_event('review_code_verify', subject=existing.address, ip=client_ip, ok=True, now=now)
            if self.test_access:
                if not self.test_access.allowed(existing.address):
                    self.test_access.limit_reusable_attempt(test_invitation, now)
                self.test_access.accept_existing(existing, test_invitation, now)
            return existing, False
        if source_authentication or (not allow_registration and not self.test_access):
            raise IdentityError("IDENTITY_SERVER_INVITATION", "server.invite_required", 403)
        if self.test_access:
            self.test_access.limit_reusable_attempt(test_invitation, now)
        return self._register(normalized, requirements, client_ip, now, test_invitation=test_invitation)

    def _login(self, account: Account, client_ip: str, now: int) -> Account:
        if account.status != "active":
            self._store.record_event("login", subject=account.address, ip=client_ip, ok=False, detail="inactive", now=now)
            raise IdentityError("IDENTITY_ACCOUNT_DISABLED", "該帳戶已停用", 403)
        self._store.record_event("login", subject=account.address, ip=client_ip, ok=True, now=now)
        return account

    def _register(self, email: str, requirements, client_ip: str, now: int, *, test_invitation="") -> tuple[Account, bool]:
        if requirements.require_phone or requirements.require_real_name or not requirements.require_email:
            raise IdentityError("IDENTITY_REGISTRATION_UNSUPPORTED", "本節點的註冊要求暫不支持郵箱註冊", 403)
        if requirements.default_custody != "node":
            raise IdentityError("IDENTITY_REGISTRATION_UNSUPPORTED", "本節點的註冊要求暫不支持節點託管密鑰", 403)
        key = generate_account_key()
        display_name = ""  # The allocated GuDuu number is the default until a nickname is set.
        IdentityDocument(key.address, "person", "node", self._settings.server_name, display_name)
        sealed = self._keyring.seal(key)
        try:
            self._store.create_account(
                address=key.address,
                issuer=self._settings.server_name,
                display_name=display_name,
                email=email,
                sealed=sealed,
                now=now,
                registration_guard=(lambda conn, address: self.test_access.consume(conn, email, test_invitation, address, now)) if self.test_access else None,
            )
        except EmailTaken:
            # Concurrent registration for the same email: another request created the account, so treat this as sign-in.
            existing = self._store.account_by_email(email)
            if existing is None:
                raise IdentityError("IDENTITY_UNAVAILABLE", "註冊暫時不可用", 503) from None
            if existing.status != "active":
                raise IdentityError("IDENTITY_ACCOUNT_DISABLED", "該帳戶已停用", 403)
            if self.test_access and not self.test_access.allowed(existing.address):
                from .test_access import denied
                raise denied()
            return existing, False
        self._store.record_event("register", subject=key.address, ip=client_ip, ok=True, now=now)
        return self._store.account_by_address(key.address) or Account(key.address, display_name, email, "active"), True

    def account(self, address: str) -> Optional[Account]:
        return self._store.account_by_address(address)
