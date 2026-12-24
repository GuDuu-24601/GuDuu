# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Account addresses: `guduu1…`; see docs/specs/IDENTITY_ADDRESS.md for the rules."""

from __future__ import annotations

import hashlib

from . import bech32
from .ripemd160 import ripemd160

ACCOUNT_HRP = "guduu"
ADDRESS_BYTES = 20
ADDRESS_LENGTH = 44
COMPRESSED_PUBKEY_BYTES = 33


class AddressError(ValueError):
    pass


def hash160(data: bytes) -> bytes:
    return ripemd160(hashlib.sha256(data).digest())


def address_from_public_key(compressed_public_key: bytes, hrp: str = ACCOUNT_HRP) -> str:
    """Derive an address from a 33-byte compressed secp256k1 public key."""
    if (
        not isinstance(compressed_public_key, (bytes, bytearray))
        or len(compressed_public_key) != COMPRESSED_PUBKEY_BYTES
        or compressed_public_key[0] not in (2, 3)
    ):
        raise AddressError("需要 33 字節壓縮公鑰")
    return encode_address(hash160(bytes(compressed_public_key)), hrp)


def encode_address(payload: bytes, hrp: str = ACCOUNT_HRP) -> str:
    if len(payload) != ADDRESS_BYTES:
        raise AddressError("地址載荷必須為 20 字節")
    return bech32.encode(hrp, bech32.convertbits(payload, 8, 5, True))


def decode_address(address: str, hrp: str = ACCOUNT_HRP) -> bytes:
    """Validate and return the 20-byte payload; reject all invalid input without correction."""
    try:
        got_hrp, data = bech32.decode(address)
        payload = bytes(bech32.convertbits(data, 5, 8, False))
    except bech32.Bech32Error as exc:
        raise AddressError(f"地址不合法：{exc}") from None
    if got_hrp != hrp:
        raise AddressError("地址前綴不符")
    if len(payload) != ADDRESS_BYTES:
        raise AddressError("地址載荷必須為 20 字節")
    return payload


def is_account_address(value: object) -> bool:
    if not isinstance(value, str) or len(value) != ADDRESS_LENGTH:
        return False
    try:
        decode_address(value)
    except AddressError:
        return False
    return True
