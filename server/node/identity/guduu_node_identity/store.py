# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""GuDuu Identity data access. All single-success operations use conditional updates to ensure atomicity."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from typing import Optional

from sqlalchemy import Engine, and_, case, insert, select, update
from sqlalchemy.dialects import postgresql, sqlite
from sqlalchemy.exc import IntegrityError

from guduu_identity import SealedKey

from . import schema


@dataclass(frozen=True)
class Account:
    address: str
    display_name: str
    email: str
    status: str


@dataclass(frozen=True)
class StoredCode:
    code_hash: str
    client_id: str
    address: str
    redirect_uri: str
    scope: str
    nonce: Optional[str]
    auth_time: int
    code_challenge: str
    code_challenge_method: str

    # Authlib authorization-code model interface
    def get_redirect_uri(self) -> str:
        return self.redirect_uri

    def get_scope(self) -> str:
        return self.scope

    def get_nonce(self) -> Optional[str]:
        return self.nonce

    def get_auth_time(self) -> int:
        return self.auth_time

    def get_acr(self) -> None:
        return None

    def get_amr(self) -> None:
        # The code table predates multiple authentication methods. Do not assert
        # local OTP for a session established by a trusted external provider.
        return None


@dataclass(frozen=True)
class StoredToken:
    client_id: str
    address: str
    scope: str
    issued_at: int
    expires_at: int
    revoked: bool


class EmailTaken(RuntimeError):
    pass


class IdentityStore:
    def __init__(self, engine: Engine) -> None:
        schema.validate_schema(engine)
        self._engine = engine
        dialect = engine.dialect.name
        if dialect == "postgresql":
            self._insert = postgresql.insert
        elif dialect == "sqlite":
            self._insert = sqlite.insert
        else:
            raise schema.SchemaError(f"不支持的數據庫：{dialect}")

    # ── Accounts ────────────────────────────────────────────────────────

    def account_by_email(self, email: str) -> Optional[Account]:
        query = (
            select(schema.account.c.address, schema.account.c.display_name, schema.account.c.status, schema.email.c.email)
            .join(schema.email, schema.email.c.address == schema.account.c.address)
            .where(schema.email.c.email == email)
        )
        with self._engine.connect() as conn:
            row = conn.execute(query).first()
        return Account(row.address, row.display_name, row.email, row.status) if row else None

    def account_by_number(self, number: str) -> Optional[Account]:
        from sqlalchemy import inspect
        from .people import people
        with self._engine.connect() as conn:
            if not inspect(conn).has_table(people.name):
                return None
            row = conn.execute(select(schema.account.c.address, schema.account.c.display_name,
                schema.account.c.status, schema.email.c.email).select_from(people)
                .join(schema.account, people.c.address == schema.account.c.address)
                .join(schema.email, schema.email.c.address == schema.account.c.address)
                .where(people.c.number == number, schema.account.c.kind == 'person',
                    schema.account.c.status == 'active', schema.email.c.verified_at > 0)).first()
        return Account(row.address, row.display_name, row.email, row.status) if row else None

    def account_by_address(self, address: str) -> Optional[Account]:
        query = (
            select(schema.account.c.address, schema.account.c.display_name, schema.account.c.status, schema.email.c.email)
            .join(schema.email, schema.email.c.address == schema.account.c.address, isouter=True)
            .where(schema.account.c.address == address)
        )
        with self._engine.connect() as conn:
            row = conn.execute(query).first()
        return Account(row.address, row.display_name, row.email or "", row.status) if row else None

    def create_account(
        self, *, address: str, issuer: str, display_name: str, email: str, sealed: SealedKey, now: int, registration_guard=None
    ) -> None:
        """Write the account, email, and custodial key in one transaction; roll everything back if the email is already taken."""
        try:
            with self._engine.begin() as conn:
                if registration_guard is not None:
                    registration_guard(conn, address)
                conn.execute(
                    insert(schema.account).values(
                        address=address,
                        kind="person",
                        custody="node",
                        issuer=issuer,
                        display_name=display_name,
                        status="active",
                        created_at=now,
                    )
                )
                from .people import ensure_person
                ensure_person(conn, address, display_name)
                conn.execute(insert(schema.email).values(email=email, address=address, verified_at=now))
                conn.execute(
                    insert(schema.custodial_key).values(
                        address=address,
                        master_key_version=sealed.master_key_version,
                        nonce=sealed.nonce,
                        ciphertext=sealed.ciphertext,
                    )
                )
        except IntegrityError:
            raise EmailTaken(email) from None

    def active_custody_key(self, address: str) -> Optional[SealedKey]:
        """Only active person identities explicitly held by this node may sign."""
        with self._engine.connect() as conn:
            row = conn.execute(select(schema.custodial_key).join(
                schema.account, schema.account.c.address == schema.custodial_key.c.address
            ).where(schema.account.c.address == address, schema.account.c.status == "active",
                    schema.account.c.kind == "person", schema.account.c.custody == "node")).first()
        if row is None:
            return None
        return SealedKey(row.address, row.master_key_version, bytes(row.nonce), bytes(row.ciphertext))

    def sealed_key(self, address: str) -> Optional[SealedKey]:
        with self._engine.connect() as conn:
            row = conn.execute(
                select(schema.custodial_key).where(schema.custodial_key.c.address == address)
            ).first()
        if not row:
            return None
        return SealedKey(row.address, row.master_key_version, bytes(row.nonce), bytes(row.ciphertext))

    # ── Email verification codes ──────────────────────────────────────────────────

    def pending_code_created_at(self, challenge: str, now: int) -> Optional[int]:
        """Delivery time of a usable (unconsumed, unexpired) verification code, or None if absent."""
        c = schema.email_code.c
        with self._engine.connect() as conn:
            row = conn.execute(
                select(c.created_at).where(
                    and_(c.challenge == challenge, c.consumed.is_(False), c.expires_at > now)
                )
            ).first()
        return row.created_at if row else None

    def put_code(self, challenge: str, digest: str, now: int, expires_at: int) -> None:
        stmt = self._insert(schema.email_code).values(
            challenge=challenge, digest=digest, created_at=now, expires_at=expires_at, attempts=0, consumed=False
        )
        stmt = stmt.on_conflict_do_update(
            index_elements=[schema.email_code.c.challenge],
            set_=dict(digest=digest, created_at=now, expires_at=expires_at, attempts=0, consumed=False),
        )
        with self._engine.begin() as conn:
            conn.execute(stmt)

    def discard_code(self, challenge: str, digest: str) -> None:
        with self._engine.begin() as conn:
            conn.execute(
                update(schema.email_code)
                .where(and_(schema.email_code.c.challenge == challenge, schema.email_code.c.digest == digest))
                .values(consumed=True)
            )

    def consume_code(self, challenge: str, digest: str, now: int, max_attempts: int) -> bool:
        """Consume and return True if the code is correct, unexpired, unused, and within the attempt limit; otherwise count one failure."""
        c = schema.email_code.c
        live = and_(c.challenge == challenge, c.consumed.is_(False), c.expires_at > now, c.attempts < max_attempts)
        with self._engine.begin() as conn:
            hit = conn.execute(update(schema.email_code).where(and_(live, c.digest == digest)).values(consumed=True))
            if hit.rowcount == 1:
                return True
            conn.execute(update(schema.email_code).where(live).values(attempts=c.attempts + 1))
        return False

    # ── OAuth authorization codes and access tokens (HMAC digests only)──────────────────────

    def put_oauth_code(self, stored: StoredCode, expires_at: int) -> None:
        with self._engine.begin() as conn:
            conn.execute(
                insert(schema.oauth_code).values(
                    code_hash=stored.code_hash,
                    client_id=stored.client_id,
                    address=stored.address,
                    redirect_uri=stored.redirect_uri,
                    scope=stored.scope,
                    nonce=stored.nonce,
                    auth_time=stored.auth_time,
                    code_challenge=stored.code_challenge,
                    code_challenge_method=stored.code_challenge_method,
                    expires_at=expires_at,
                    used=False,
                )
            )

    def claim_oauth_code(self, code_hash: str, client_id: str, now: int) -> Optional[StoredCode]:
        """Atomically mark an authorization code as used; a concurrent second redemption receives None."""
        c = schema.oauth_code.c
        with self._engine.begin() as conn:
            claimed = conn.execute(
                update(schema.oauth_code)
                .where(and_(c.code_hash == code_hash, c.client_id == client_id, c.used.is_(False), c.expires_at > now))
                .values(used=True)
            )
            if claimed.rowcount != 1:
                return None
            row = conn.execute(select(schema.oauth_code).where(c.code_hash == code_hash)).first()
        return StoredCode(
            row.code_hash,
            row.client_id,
            row.address,
            row.redirect_uri,
            row.scope,
            row.nonce,
            row.auth_time,
            row.code_challenge,
            row.code_challenge_method,
        )

    def put_access_token(
        self, token_hash: str, client_id: str, address: str, scope: str, issued_at: int, expires_at: int
    ) -> None:
        with self._engine.begin() as conn:
            conn.execute(
                insert(schema.access_token).values(
                    token_hash=token_hash,
                    client_id=client_id,
                    address=address,
                    scope=scope,
                    issued_at=issued_at,
                    expires_at=expires_at,
                    revoked=False,
                )
            )

    def access_token(self, token_hash: str) -> Optional[StoredToken]:
        with self._engine.connect() as conn:
            row = conn.execute(
                select(schema.access_token).where(schema.access_token.c.token_hash == token_hash)
            ).first()
        if not row:
            return None
        return StoredToken(row.client_id, row.address, row.scope, row.issued_at, row.expires_at, bool(row.revoked))

    # ── Rate limits and audit ──────────────────────────────────────────────────

    def hit_rate(self, key: str, window_seconds: int, now: int) -> int:
        """Count within a fixed window and return its cumulative count. Store only the SHA-256 of the key."""
        bucket = hashlib.sha256(key.encode("utf-8")).hexdigest()
        window = now - now % window_seconds
        c = schema.rate_bucket.c
        stmt = self._insert(schema.rate_bucket).values(bucket=bucket, window_start=window, count=1)
        stmt = stmt.on_conflict_do_update(
            index_elements=[c.bucket],
            set_=dict(
                count=case((c.window_start == window, c.count + 1), else_=1),
                window_start=window,
            ),
        ).returning(c.count)
        with self._engine.begin() as conn:
            return int(conn.execute(stmt).scalar_one())

    def record_event(self, kind: str, *, subject: str = "", ip: str = "", ok: bool, detail: str = "", now: int) -> None:
        ip_hash = hashlib.sha256(ip.encode("utf-8")).hexdigest() if ip else ""
        with self._engine.begin() as conn:
            conn.execute(
                insert(schema.event).values(
                    kind=kind[:32], subject=subject[:44], ip_hash=ip_hash, ok=ok, detail=detail[:128], created_at=now
                )
            )
