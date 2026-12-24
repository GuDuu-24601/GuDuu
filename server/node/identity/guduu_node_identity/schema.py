# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""GuDuu Identity storage tables. The node owns the engine; tables may be explicitly created in new databases, while existing databases are validated without modification."""

from __future__ import annotations

from sqlalchemy import (
    BigInteger,
    Boolean,
    Column,
    Engine,
    ForeignKey,
    Integer,
    LargeBinary,
    MetaData,
    String,
    Table,
    inspect,
)

metadata = MetaData()

account = Table(
    "identity_account",
    metadata,
    Column("address", String(44), primary_key=True),
    Column("kind", String(16), nullable=False),
    Column("custody", String(8), nullable=False),
    Column("issuer", String(255), nullable=False),
    Column("display_name", String(64), nullable=False, default=""),
    Column("status", String(16), nullable=False, default="active"),
    Column("created_at", BigInteger, nullable=False),
)

email = Table(
    "identity_email",
    metadata,
    Column("email", String(254), primary_key=True),
    Column("address", String(44), ForeignKey("identity_account.address"), nullable=False, unique=True),
    Column("verified_at", BigInteger, nullable=False),
)

custodial_key = Table(
    "identity_custodial_key",
    metadata,
    Column("address", String(44), ForeignKey("identity_account.address"), primary_key=True),
    Column("master_key_version", Integer, nullable=False),
    Column("nonce", LargeBinary(12), nullable=False),
    Column("ciphertext", LargeBinary(64), nullable=False),
)

email_code = Table(
    "identity_email_code",
    metadata,
    Column("challenge", String(64), primary_key=True),
    Column("digest", String(64), nullable=False),
    Column("created_at", BigInteger, nullable=False),
    Column("expires_at", BigInteger, nullable=False),
    Column("attempts", Integer, nullable=False, default=0),
    Column("consumed", Boolean, nullable=False, default=False),
)

oauth_code = Table(
    "identity_oauth_code",
    metadata,
    Column("code_hash", String(64), primary_key=True),
    Column("client_id", String(64), nullable=False),
    Column("address", String(44), ForeignKey("identity_account.address"), nullable=False),
    Column("redirect_uri", String(2048), nullable=False),
    Column("scope", String(255), nullable=False),
    Column("nonce", String(255), nullable=True),
    Column("auth_time", BigInteger, nullable=False),
    Column("code_challenge", String(128), nullable=False),
    Column("code_challenge_method", String(8), nullable=False),
    Column("expires_at", BigInteger, nullable=False),
    Column("used", Boolean, nullable=False, default=False),
)

access_token = Table(
    "identity_access_token",
    metadata,
    Column("token_hash", String(64), primary_key=True),
    Column("client_id", String(64), nullable=False),
    Column("address", String(44), ForeignKey("identity_account.address"), nullable=False),
    Column("scope", String(255), nullable=False),
    Column("issued_at", BigInteger, nullable=False),
    Column("expires_at", BigInteger, nullable=False),
    Column("revoked", Boolean, nullable=False, default=False),
)

rate_bucket = Table(
    "identity_rate_bucket",
    metadata,
    Column("bucket", String(64), primary_key=True),
    Column("window_start", BigInteger, nullable=False),
    Column("count", Integer, nullable=False),
)

event = Table(
    "identity_event",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("kind", String(32), nullable=False),
    Column("subject", String(44), nullable=False, default=""),
    Column("ip_hash", String(64), nullable=False, default=""),
    Column("ok", Boolean, nullable=False),
    Column("detail", String(128), nullable=False, default=""),
    Column("created_at", BigInteger, nullable=False),
)


class SchemaError(RuntimeError):
    pass


def install_schema(engine: Engine) -> None:
    """Explicitly create tables for a new database; existing tables are not modified."""
    metadata.create_all(engine)
    validate_schema(engine)


def validate_schema(engine: Engine) -> None:
    inspector = inspect(engine)
    existing = set(inspector.get_table_names())
    missing = [t.name for t in metadata.sorted_tables if t.name not in existing]
    if missing:
        raise SchemaError(f"身份庫缺少表：{', '.join(missing)}")
    for table in metadata.sorted_tables:
        columns = {c["name"] for c in inspector.get_columns(table.name)}
        absent = [c.name for c in table.columns if c.name not in columns]
        if absent:
            raise SchemaError(f"表 {table.name} 缺少列：{', '.join(absent)}")
