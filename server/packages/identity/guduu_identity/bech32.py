# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Bech32 (BIP-173) encoding and decoding. Accept Bech32 only, not Bech32m, and lowercase only."""

from __future__ import annotations

from typing import Iterable, List, Sequence, Tuple

CHARSET = "qpzry9x8gf2tvdw0s3jn54khce6mua7l"
_BECH32_CONST = 1
_MAX_LENGTH = 90


class Bech32Error(ValueError):
    pass


def _polymod(values: Iterable[int]) -> int:
    generators = (0x3B6A57B2, 0x26508E6D, 0x1EA119FA, 0x3D4233DD, 0x2A1462B3)
    chk = 1
    for value in values:
        top = chk >> 25
        chk = (chk & 0x1FFFFFF) << 5 ^ value
        for i in range(5):
            if (top >> i) & 1:
                chk ^= generators[i]
    return chk


def _hrp_expand(hrp: str) -> List[int]:
    return [ord(c) >> 5 for c in hrp] + [0] + [ord(c) & 31 for c in hrp]


def _checksum(hrp: str, data: Sequence[int]) -> List[int]:
    polymod = _polymod(_hrp_expand(hrp) + list(data) + [0] * 6) ^ _BECH32_CONST
    return [(polymod >> 5 * (5 - i)) & 31 for i in range(6)]


def convertbits(data: Iterable[int], from_bits: int, to_bits: int, pad: bool) -> List[int]:
    acc = 0
    bits = 0
    out: List[int] = []
    maxv = (1 << to_bits) - 1
    for value in data:
        if value < 0 or value >> from_bits:
            raise Bech32Error("數據位超出範圍")
        acc = (acc << from_bits) | value
        bits += from_bits
        while bits >= to_bits:
            bits -= to_bits
            out.append((acc >> bits) & maxv)
    if pad:
        if bits:
            out.append((acc << (to_bits - bits)) & maxv)
    elif bits >= from_bits or ((acc << (to_bits - bits)) & maxv):
        raise Bech32Error("填充位不合法")
    return out


def encode(hrp: str, data: Sequence[int]) -> str:
    if not hrp or hrp != hrp.lower() or any(ord(c) < 33 or ord(c) > 126 for c in hrp):
        raise Bech32Error("HRP 不合法")
    if any(v < 0 or v > 31 for v in data):
        raise Bech32Error("數據不是 5 位分組")
    result = hrp + "1" + "".join(CHARSET[d] for d in list(data) + _checksum(hrp, data))
    if len(result) > _MAX_LENGTH:
        raise Bech32Error("編碼結果過長")
    return result


def decode(value: str) -> Tuple[str, List[int]]:
    if not isinstance(value, str) or not value or len(value) > _MAX_LENGTH:
        raise Bech32Error("長度不合法")
    if any(ord(c) < 33 or ord(c) > 126 for c in value):
        raise Bech32Error("含非法字符")
    if value != value.lower():
        raise Bech32Error("只接受小寫")
    pos = value.rfind("1")
    if pos < 1 or pos + 7 > len(value):
        raise Bech32Error("分隔符位置不合法")
    hrp = value[:pos]
    try:
        data = [CHARSET.index(c) for c in value[pos + 1:]]
    except ValueError:
        raise Bech32Error("含非 Bech32 字符") from None
    if _polymod(_hrp_expand(hrp) + data) != _BECH32_CONST:
        raise Bech32Error("校驗和錯誤或不是 Bech32")
    return hrp, data[:-6]
