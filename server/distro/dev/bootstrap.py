#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""生成本地開發環境的全部密鑰與配置到 distro/dev/.state/（不入庫），並寫入 distro/dev/.env。

    python distro/dev/bootstrap.py          # 首次生成
    python distro/dev/bootstrap.py --force  # 丟棄舊的開發密鑰重新生成（需同時 docker compose down -v）

只用於本機回環開發環境；生成的值不得用於任何對外節點。
"""

from __future__ import annotations

import argparse
import base64
import json
import os
import re
import secrets
import shutil
import string
import sys
from pathlib import Path

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec, ed25519, rsa

ROOT = Path(__file__).resolve().parent
STATE = ROOT / ".state"
PROVIDER_ID = "01JB0000000000000000000001"
_PLACEHOLDER = re.compile(r"\{\{([A-Z_]+)\}\}")


def _write(path: Path, data: bytes | str, mode: int = 0o600) -> None:
    raw = data.encode("utf-8") if isinstance(data, str) else data
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, mode)
    try:
        os.write(fd, raw)
    finally:
        os.close(fd)
    os.chmod(path, mode)


def _pem(key) -> bytes:
    return key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
    )


def _render(template: str, values: dict[str, str]) -> str:
    def replace(match: re.Match) -> str:
        return values[match.group(1)]

    return _PLACEHOLDER.sub(replace, template)


def generate(state: Path, env_path: Path | None = None) -> None:
    """Create fresh development state; never overwrite an existing directory."""
    secret_dir = state / "secrets"
    state.mkdir(parents=True, mode=0o700)
    secret_dir.mkdir(mode=0o700)

    values = {
        "SYNAPSE_DB_PASSWORD": secrets.token_hex(24),
        "MAS_DB_PASSWORD": secrets.token_hex(24),
        "IDENTITY_DB_PASSWORD": secrets.token_hex(24),
        "MAS_ENCRYPTION": secrets.token_hex(32),
        "MAS_SYNAPSE_SECRET": secrets.token_hex(32),
        "IDENTITY_CLIENT_SECRET": secrets.token_hex(32),
        "SYNAPSE_MACAROON": secrets.token_hex(32),
        "SYNAPSE_FORM": secrets.token_hex(32),
    }

    # GuDuu Identity
    _write(secret_dir / "identity_master.key", secrets.token_bytes(32))
    _write(secret_dir / "identity_signing.pem", _pem(rsa.generate_private_key(public_exponent=65537, key_size=2048)))
    _write(secret_dir / "identity_client.secret", values["IDENTITY_CLIENT_SECRET"])
    _write(
        secret_dir / "identity_db.url",
        f"postgresql+psycopg://identity:{values['IDENTITY_DB_PASSWORD']}@postgres:5432/identity",
    )
    identity = {
        "issuer": "http://localhost:8090",
        "server_name": "localhost",
        "web_client_url": "https://localhost",
        "personal_workspace": {"matrix_url": "http://localhost:8008", "namespace": "dev-node",
                               "personal_origin": "http://guduu-personal-api:8095"},
        "master_key_path": "/state/secrets/identity_master.key",
        "master_key_version": 1,
        "signing_key_path": "/state/secrets/identity_signing.pem",
        "client_id": "mas",
        "client_secret_path": "/state/secrets/identity_client.secret",
        "redirect_uris": [f"http://localhost:8080/upstream/callback/{PROVIDER_ID}"],
        "database_url_path": "/state/secrets/identity_db.url",
    }
    _write(state / "identity.json", json.dumps(identity, indent=2) + "\n", 0o644)
    _write(state / "codes.jsonl", b"")

    # MAS
    _write(secret_dir / "mas_rsa.pem", _pem(rsa.generate_private_key(public_exponent=65537, key_size=2048)))
    _write(secret_dir / "mas_ec.pem", _pem(ec.generate_private_key(ec.SECP256R1())))
    _write(state / "mas.yaml", _render((ROOT / "templates" / "mas.yaml").read_text(), values))

    # Synapse：簽名密鑰格式為 "ed25519 <key id> <無填充 base64 種子>"
    seed = ed25519.Ed25519PrivateKey.generate().private_bytes(
        serialization.Encoding.Raw, serialization.PrivateFormat.Raw, serialization.NoEncryption()
    )
    key_id = "a_" + "".join(secrets.choice(string.ascii_letters + string.digits) for _ in range(4))
    _write(
        secret_dir / "synapse.signing.key",
        f"ed25519 {key_id} {base64.b64encode(seed).decode().rstrip('=')}\n",
    )
    _write(state / "homeserver.yaml", _render((ROOT / "templates" / "homeserver.yaml").read_text(), values))
    _write(state / "synapse.log.config", (ROOT / "templates" / "synapse.log.config").read_text(), 0o644)
    (state / "synapse-data").mkdir(mode=0o700)

    # PostgreSQL 與 compose 變量
    _write(
        state / "postgres.env",
        "\n".join(
            [
                f"POSTGRES_PASSWORD={secrets.token_hex(24)}",
                f"SYNAPSE_DB_PASSWORD={values['SYNAPSE_DB_PASSWORD']}",
                f"MAS_DB_PASSWORD={values['MAS_DB_PASSWORD']}",
                f"IDENTITY_DB_PASSWORD={values['IDENTITY_DB_PASSWORD']}",
            ]
        )
        + "\n",
    )
    if env_path is not None:
        _write(env_path, f"HOST_UID={os.getuid()}\nHOST_GID={os.getgid()}\n")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--force", action="store_true")
    args = parser.parse_args()
    if STATE.exists():
        if not args.force:
            print(f"{STATE} 已存在；如需重新生成請加 --force", file=sys.stderr)
            return 1
        shutil.rmtree(STATE)
    generate(STATE, ROOT / ".env")
    print(f"開發環境已生成：{STATE}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
