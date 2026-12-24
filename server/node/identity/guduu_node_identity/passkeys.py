# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Optional WebAuthn credentials; challenges are single-use and browser-bound."""
import hashlib
import hmac
import json
import secrets
from urllib.parse import urlsplit
from sqlalchemy import Table, Column, MetaData, String, LargeBinary, BigInteger, Boolean, Text, select, update, delete, inspect
from webauthn import generate_registration_options, generate_authentication_options, verify_registration_response, verify_authentication_response
from webauthn.helpers import options_to_json, bytes_to_base64url
from webauthn.helpers.structs import AuthenticatorSelectionCriteria, ResidentKeyRequirement, UserVerificationRequirement, PublicKeyCredentialDescriptor
from .service import IdentityError

metadata = MetaData()
credentials = Table("identity_passkey", metadata,
    Column("id", String(1024), primary_key=True),
    Column("address", String(44), nullable=False, index=True),
    Column("public_key", LargeBinary, nullable=False),
    Column("sign_count", BigInteger, nullable=False),
    Column("created_at", BigInteger, nullable=False),
    Column("last_used_at", BigInteger, nullable=False))
challenges = Table("identity_passkey_challenge", metadata,
    Column("id", String(64), primary_key=True),
    Column("binding", String(64), nullable=False),
    Column("kind", String(16), nullable=False),
    Column("address", String(44), nullable=False),
    Column("challenge", LargeBinary, nullable=False),
    Column("context", Text, nullable=False),
    Column("expires_at", BigInteger, nullable=False),
    Column("used", Boolean, nullable=False))

def install_schema(engine):
    metadata.create_all(engine)

def failure():
    return IdentityError("IDENTITY_PASSKEY_INVALID", "passkey.failed", 400)

class Passkeys:
    def __init__(self, engine, origin, secret):
        url = urlsplit(origin)
        if url.scheme != "https" or not url.hostname or url.username or url.password or url.path not in ("", "/") or url.query or url.fragment:
            raise ValueError("Passkey origin must be an explicit HTTPS origin")
        self.origin = origin.rstrip("/")
        self.rp_id = url.hostname
        self.engine = engine
        self.secret = secret
        if not all(inspect(engine).has_table(t.name) for t in (credentials, challenges)):
            raise ValueError("Explicit passkey schema installation is required")

    def handle(self, address):
        return hmac.digest(self.secret, ("passkey-user|" + address).encode(), "sha256")

    def list(self, address):
        with self.engine.connect() as conn:
            return [dict(row) for row in conn.execute(select(credentials.c.id, credentials.c.created_at, credentials.c.last_used_at).where(credentials.c.address == address)).mappings()]

    def begin(self, kind, binding, now, *, address="", name="", context=None):
        if kind not in ("register", "login") or not binding or (kind == "register" and not address):
            raise failure()
        challenge = secrets.token_bytes(32)
        if kind == "register":
            existing = self.list(address)
            if len(existing) >= 5:
                raise IdentityError("IDENTITY_PASSKEY_LIMIT", "passkey.limit", 400)
            from webauthn.helpers import base64url_to_bytes
            options = generate_registration_options(rp_id=self.rp_id, rp_name="GuDuu OS",
                user_id=self.handle(address), user_name=name or address, challenge=challenge,
                exclude_credentials=[PublicKeyCredentialDescriptor(id=base64url_to_bytes(row["id"])) for row in existing],
                authenticator_selection=AuthenticatorSelectionCriteria(resident_key=ResidentKeyRequirement.REQUIRED, user_verification=UserVerificationRequirement.REQUIRED))
        else:
            options = generate_authentication_options(rp_id=self.rp_id, challenge=challenge, user_verification=UserVerificationRequirement.REQUIRED)
        token = secrets.token_urlsafe(32)
        with self.engine.begin() as conn:
            conn.execute(delete(challenges).where(challenges.c.expires_at < now))
            conn.execute(challenges.insert().values(id=hashlib.sha256(token.encode()).hexdigest(), binding=hashlib.sha256(binding.encode()).hexdigest(),
                kind=kind, address=address, challenge=challenge, context=json.dumps(context or {}), expires_at=now+180, used=False))
        return {"challenge_id": token, "publicKey": json.loads(options_to_json(options))}

    def finish(self, token, binding, kind, response, now, *, address=""):
        if not isinstance(token, str) or len(token) > 64 or not isinstance(response, dict):
            raise failure()
        key = hashlib.sha256(token.encode()).hexdigest()
        # Consume before verification, including failed attempts; do not replay a signature.
        with self.engine.begin() as conn:
            row = conn.execute(select(challenges).where(challenges.c.id == key)).mappings().first()
            if not row or row["used"] or row["expires_at"] < now or row["kind"] != kind or row["address"] != address or not hmac.compare_digest(row["binding"], hashlib.sha256(binding.encode()).hexdigest()):
                raise failure()
            if conn.execute(update(challenges).where(challenges.c.id == key, challenges.c.used == False).values(used=True)).rowcount != 1:
                raise failure()
        try:
            if kind == "register":
                result = verify_registration_response(credential=response, expected_challenge=row["challenge"], expected_rp_id=self.rp_id,
                    expected_origin=self.origin, require_user_verification=True)
                identifier = bytes_to_base64url(result.credential_id)
                if len(identifier) > 1024:
                    raise failure()
                with self.engine.begin() as conn:
                    conn.execute(credentials.insert().values(id=identifier, address=address, public_key=result.credential_public_key,
                        sign_count=result.sign_count, created_at=now, last_used_at=now))
            else:
                with self.engine.connect() as conn:
                    credential = conn.execute(select(credentials).where(credentials.c.id == response.get("id", ""))).mappings().first()
                if not credential:
                    raise failure()
                from webauthn.helpers import base64url_to_bytes
                if not hmac.compare_digest(base64url_to_bytes(response["response"]["userHandle"]), self.handle(credential["address"])):
                    raise failure()
                result = verify_authentication_response(credential=response, expected_challenge=row["challenge"],
                    expected_rp_id=self.rp_id, expected_origin=self.origin,
                    credential_public_key=credential["public_key"], credential_current_sign_count=credential["sign_count"], require_user_verification=True)
                with self.engine.begin() as conn:
                    changed = conn.execute(update(credentials).where(credentials.c.id == credential["id"],
                        credentials.c.sign_count == credential["sign_count"]).values(sign_count=result.new_sign_count, last_used_at=now))
                    if changed.rowcount != 1:
                        raise failure()
                address = credential["address"]
        except Exception:
            raise failure() from None
        return address, json.loads(row["context"])

    def remove(self, address, identifier):
        with self.engine.begin() as conn:
            return conn.execute(delete(credentials).where(credentials.c.address == address, credentials.c.id == identifier)).rowcount == 1
