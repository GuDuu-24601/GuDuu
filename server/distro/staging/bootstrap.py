#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Generate a server's keys and render its configuration templates."""

from __future__ import annotations

import base64
import json
import os
import re
import secrets
import string
from pathlib import Path

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec, ed25519, rsa

PROVIDER_ID = "01JB0000000000000000000001"
_PLACEHOLDER = re.compile(r"\{\{([A-Z_]+)\}\}")
_DOMAIN_RE = re.compile(r"^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?(\.[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?)+$")


def _write(path: Path, data: bytes | str, mode: int = 0o600) -> None:
    raw = data.encode("utf-8") if isinstance(data, str) else data
    tmp = path.with_name(path.name + ".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, mode)
    try:
        os.write(fd, raw)
    finally:
        os.close(fd)
    os.chmod(tmp, mode)
    os.replace(tmp, path)


def _pem(key) -> bytes:
    return key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
    )


def _render(template: str, values: dict[str, str]) -> str:
    return _PLACEHOLDER.sub(lambda m: values[m.group(1)], template)


def _generate(secrets_dir: Path) -> dict[str, str]:
    values = {
        "POSTGRES_PASSWORD": secrets.token_hex(24),
        "SYNAPSE_DB_PASSWORD": secrets.token_hex(24),
        "MAS_DB_PASSWORD": secrets.token_hex(24),
        "IDENTITY_DB_PASSWORD": secrets.token_hex(24),
        "MAS_ENCRYPTION": secrets.token_hex(32),
        "MAS_SYNAPSE_SECRET": secrets.token_hex(32),
        "IDENTITY_CLIENT_SECRET": secrets.token_hex(32),
        "SYNAPSE_MACAROON": secrets.token_hex(32),
        "SYNAPSE_FORM": secrets.token_hex(32),
    }
    _write(secrets_dir / "identity_master.key", secrets.token_bytes(32))
    _write(secrets_dir / "identity_signing.pem", _pem(rsa.generate_private_key(public_exponent=65537, key_size=3072)))
    _write(secrets_dir / "identity_client.secret", values["IDENTITY_CLIENT_SECRET"])
    _write(
        secrets_dir / "identity_db.url",
        f"postgresql+psycopg://identity:{values['IDENTITY_DB_PASSWORD']}@postgres:5432/identity",
    )
    _write(secrets_dir / "mas_rsa.pem", _pem(rsa.generate_private_key(public_exponent=65537, key_size=3072)))
    _write(secrets_dir / "mas_ec.pem", _pem(ec.generate_private_key(ec.SECP256R1())))
    seed = ed25519.Ed25519PrivateKey.generate().private_bytes(
        serialization.Encoding.Raw, serialization.PrivateFormat.Raw, serialization.NoEncryption()
    )
    key_id = "a_" + "".join(secrets.choice(string.ascii_letters + string.digits) for _ in range(4))
    _write(secrets_dir / "synapse.signing.key", f"ed25519 {key_id} {base64.b64encode(seed).decode().rstrip('=')}\n")
    _write(secrets_dir / "values.json", json.dumps(values, indent=2) + "\n")
    return values
