# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""secp256k1 account keys and node-managed custody encryption."""

from __future__ import annotations

import os
import stat
from dataclasses import dataclass
from pathlib import Path

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from .address import address_from_public_key, decode_address

MASTER_KEY_BYTES = 32
_HKDF_SALT = b"guduu-identity-custody-v1"
_NONCE_BYTES = 12


class CustodyError(RuntimeError):
    pass


@dataclass(frozen=True)
class AccountKey:
    address: str
    public_key: bytes
    private_key: bytes

    def __repr__(self) -> str:  # Never expose private keys in logs or exceptions
        return f"AccountKey(address={self.address!r})"


@dataclass(frozen=True)
class SealedKey:
    address: str
    master_key_version: int
    nonce: bytes
    ciphertext: bytes


def _public_bytes(private: ec.EllipticCurvePrivateKey) -> bytes:
    return private.public_key().public_bytes(
        serialization.Encoding.X962, serialization.PublicFormat.CompressedPoint
    )


def generate_account_key() -> AccountKey:
    private = ec.generate_private_key(ec.SECP256K1())
    public = _public_bytes(private)
    scalar = private.private_numbers().private_value.to_bytes(32, "big")
    return AccountKey(address_from_public_key(public), public, scalar)


def account_key_from_private(private_key: bytes) -> AccountKey:
    if len(private_key) != 32:
        raise CustodyError("私鑰必須為 32 字節")
    try:
        private = ec.derive_private_key(int.from_bytes(private_key, "big"), ec.SECP256K1())
    except ValueError:
        raise CustodyError("私鑰不在曲線範圍內") from None
    public = _public_bytes(private)
    return AccountKey(address_from_public_key(public), public, bytes(private_key))


def load_master_key(path: str) -> bytes:
    """Read the operator-injected node master-key file: absolute path, regular file, no symlink, owner-only read/write, and exactly 32 bytes."""
    candidate = Path(path)
    if not candidate.is_absolute():
        raise CustodyError("主密鑰路徑必須是絕對路徑")
    try:
        info = os.lstat(candidate)
    except OSError:
        raise CustodyError("主密鑰文件不可讀") from None
    if stat.S_ISLNK(info.st_mode) or not stat.S_ISREG(info.st_mode):
        raise CustodyError("主密鑰必須是普通文件，不能是符號鏈接")
    if info.st_mode & 0o077:
        raise CustodyError("主密鑰文件權限過寬，只允許屬主讀寫")
    if info.st_uid != os.geteuid():
        raise CustodyError("主密鑰文件必須屬於當前運行用戶")
    fd = os.open(candidate, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
    try:
        data = os.read(fd, MASTER_KEY_BYTES + 1)
    finally:
        os.close(fd)
    if len(data) != MASTER_KEY_BYTES:
        raise CustodyError("主密鑰必須恰好 32 字節")
    return data


class CustodialKeyring:
    """Encrypt custodial user private keys with the node master key. Each encryption key is derived by HKDF(master key, info=address)."""

    def __init__(self, master_key: bytes, version: int) -> None:
        if len(master_key) != MASTER_KEY_BYTES:
            raise CustodyError("主密鑰必須恰好 32 字節")
        if not isinstance(version, int) or version < 1:
            raise CustodyError("主密鑰版本必須為正整數")
        self._master_key = bytes(master_key)
        self.version = version

    def __repr__(self) -> str:
        return f"CustodialKeyring(version={self.version})"

    def _cipher(self, address: str) -> AESGCM:
        derived = HKDF(
            algorithm=hashes.SHA256(), length=32, salt=_HKDF_SALT, info=address.encode("ascii")
        ).derive(self._master_key)
        return AESGCM(derived)

    @staticmethod
    def _aad(address: str, version: int) -> bytes:
        return f"{address}|{version}".encode("ascii")

    def seal(self, key: AccountKey) -> SealedKey:
        decode_address(key.address)
        nonce = os.urandom(_NONCE_BYTES)
        ciphertext = self._cipher(key.address).encrypt(
            nonce, key.private_key, self._aad(key.address, self.version)
        )
        return SealedKey(key.address, self.version, nonce, ciphertext)

    def open(self, sealed: SealedKey) -> AccountKey:
        if sealed.master_key_version != self.version:
            raise CustodyError("主密鑰版本不匹配")
        try:
            private = self._cipher(sealed.address).decrypt(
                sealed.nonce, sealed.ciphertext, self._aad(sealed.address, sealed.master_key_version)
            )
        except Exception:
            raise CustodyError("託管密鑰無法解密") from None
        key = account_key_from_private(private)
        if key.address != sealed.address:
            raise CustodyError("託管密鑰與地址不符")
        return key
