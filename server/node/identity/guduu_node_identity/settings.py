# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Runtime configuration and key material for GuDuu Identity.

Keys are read only from operator-injected files (absolute path, regular file, no symlinks, owner-only read/write), never from environment variables or databases.
"""

from __future__ import annotations

import hashlib
import os
import re
import stat
from dataclasses import dataclass, field
from pathlib import Path
from typing import Tuple
from urllib.parse import urlsplit

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from guduu_identity import load_master_key

_CLIENT_ID_RE = re.compile(r"^[A-Za-z0-9._-]{3,64}$")
_SERVER_NAME_RE = re.compile(r"^[a-z0-9]([a-z0-9.-]{0,251}[a-z0-9])?(:[0-9]{1,5})?$")
_LOOPBACK_HOSTS = {"localhost", "127.0.0.1", "::1"}
_MAX_SECRET_FILE_BYTES = 16 * 1024


class SettingsError(RuntimeError):
    pass


def read_secret_file(path: str) -> bytes:
    candidate = Path(path)
    if not candidate.is_absolute():
        raise SettingsError(f"密鑰文件路徑必須是絕對路徑：{path}")
    try:
        info = os.lstat(candidate)
    except OSError:
        raise SettingsError(f"密鑰文件不可讀：{path}") from None
    if stat.S_ISLNK(info.st_mode) or not stat.S_ISREG(info.st_mode):
        raise SettingsError(f"密鑰文件必須是普通文件：{path}")
    if info.st_mode & 0o077:
        raise SettingsError(f"密鑰文件權限過寬，只允許屬主讀寫：{path}")
    if info.st_uid != os.geteuid():
        raise SettingsError(f"密鑰文件必須屬於當前運行用戶：{path}")
    fd = os.open(candidate, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
    try:
        data = os.read(fd, _MAX_SECRET_FILE_BYTES + 1)
    finally:
        os.close(fd)
    if not data or len(data) > _MAX_SECRET_FILE_BYTES:
        raise SettingsError(f"密鑰文件大小不合法：{path}")
    return data


def _check_url(value: str, what: str) -> str:
    parts = urlsplit(value)
    if parts.username or parts.password or parts.query or parts.fragment:
        raise SettingsError(f"{what} 不得包含憑據、查詢或片段")
    if parts.scheme == "https" and parts.hostname:
        return value
    if parts.scheme == "http" and parts.hostname in _LOOPBACK_HOSTS:
        return value
    raise SettingsError(f"{what} 必須是 HTTPS（僅本機回環允許 HTTP）")


def _derive(master_key: bytes, label: str) -> bytes:
    return HKDF(
        algorithm=hashes.SHA256(), length=32, salt=b"guduu-node-identity-v1", info=label.encode("ascii")
    ).derive(master_key)


@dataclass(frozen=True)
class ClientRegistration:
    client_id: str
    client_secret_sha256: bytes
    redirect_uris: Tuple[str, ...]

    def __repr__(self) -> str:
        return f"ClientRegistration(client_id={self.client_id!r}, redirect_uris={self.redirect_uris!r})"


@dataclass(frozen=True)
class IdentitySettings:
    issuer: str
    server_name: str
    master_key: bytes = field(repr=False)
    master_key_version: int
    signing_key: rsa.RSAPrivateKey = field(repr=False)
    client: ClientRegistration
    trusted_proxy_count: int = 0
    web_client_url: str | None = None

    def __post_init__(self) -> None:
        _check_url(self.issuer, "issuer")
        if self.issuer.endswith("/") or urlsplit(self.issuer).path not in ("",):
            raise SettingsError("issuer 只能是源地址，不帶路徑或結尾斜槓")
        if not _SERVER_NAME_RE.fullmatch(self.server_name):
            raise SettingsError("server_name 不合法")
        if len(self.master_key) != 32:
            raise SettingsError("主密鑰必須恰好 32 字節")
        if self.master_key_version < 1:
            raise SettingsError("主密鑰版本必須為正整數")
        if not isinstance(self.signing_key, rsa.RSAPrivateKey) or self.signing_key.key_size < 2048:
            raise SettingsError("ID Token 簽名密鑰必須是至少 2048 位的 RSA 私鑰")
        if not _CLIENT_ID_RE.fullmatch(self.client.client_id):
            raise SettingsError("client_id 不合法")
        if not self.client.redirect_uris:
            raise SettingsError("至少需要一個回調地址")
        for uri in self.client.redirect_uris:
            parts = urlsplit(_check_url(uri, "redirect_uri"))
            if parts.fragment:
                raise SettingsError("redirect_uri 不得帶片段")
        if self.web_client_url is not None:
            entry = urlsplit(_check_url(self.web_client_url, "web_client_url"))
            if entry.path not in ("", "/") or entry.query or entry.fragment:
                raise SettingsError("web_client_url 必須是客戶端源地址，不帶路徑或參數")
        if not 0 <= self.trusted_proxy_count <= 3:
            raise SettingsError("trusted_proxy_count 只允許 0～3")

    @property
    def secure_cookies(self) -> bool:
        return urlsplit(self.issuer).scheme == "https"

    @property
    def code_hmac_key(self) -> bytes:
        return _derive(self.master_key, "email-codes")

    @property
    def session_secret(self) -> bytes:
        return _derive(self.master_key, "session")

    @property
    def token_hmac_key(self) -> bytes:
        return _derive(self.master_key, "oauth-tokens")

    @classmethod
    def from_files(
        cls,
        *,
        issuer: str,
        server_name: str,
        master_key_path: str,
        master_key_version: int,
        signing_key_path: str,
        client_id: str,
        client_secret_path: str,
        redirect_uris: Tuple[str, ...],
        trusted_proxy_count: int = 0,
        web_client_url: str | None = None,
    ) -> "IdentitySettings":
        master_key = load_master_key(master_key_path)
        try:
            signing_key = serialization.load_pem_private_key(read_secret_file(signing_key_path), password=None)
        except (ValueError, TypeError):
            raise SettingsError("ID Token 簽名密鑰不是有效的未加密 PEM 私鑰") from None
        secret = read_secret_file(client_secret_path).strip()
        if len(secret) < 32:
            raise SettingsError("客戶端密鑰至少 32 字節")
        return cls(
            issuer=issuer,
            server_name=server_name,
            master_key=master_key,
            master_key_version=master_key_version,
            signing_key=signing_key,  # type: ignore[arg-type]
            client=ClientRegistration(client_id, hashlib.sha256(secret).digest(), tuple(redirect_uris)),
            trusted_proxy_count=trusted_proxy_count,
            web_client_url=web_client_url,
        )
