# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""地址推導與校驗：以 RIPEMD-160 論文與 BIP-173 官方測試向量為準。"""

from __future__ import annotations

import hashlib
import os
import unittest

from guduu_identity import AddressError, address_from_public_key, decode_address, encode_address, hash160
from guduu_identity import bech32
from guduu_identity.address import is_account_address
from guduu_identity.keys import generate_account_key
from guduu_identity.ripemd160 import ripemd160

RIPEMD160_VECTORS = {
    b"": "9c1185a5c5e9fc54612808977ee8f548b2258d31",
    b"a": "0bdc9d2d256b3ee9daae347be6f4dc835a467ffe",
    b"abc": "8eb208f7e05d987a9b044a8e98c6b087f15a0bfc",
    b"message digest": "5d0689ef49d2fae572b881b123a85ffa21595f36",
    b"abcdefghijklmnopqrstuvwxyz": "f71c27109c692c1b56bbdceb5b9d2865b3708dbc",
    b"abcdbcdecdefdefgefghfghighijhijkijkljklmklmnlmnomnopnopq": "12a053384a9c0c88e405a06c27dcf49ada62eb2b",
    b"1234567890" * 8: "9b752e45573d4b39f4dbd3323cab82bf63326bfb",
}

# BIP-173：該壓縮公鑰的 P2WPKH 地址為 bc1qw508d6qejxtdg4y5r3zarvary0c5xw7kv8f3t4。
BIP173_PUBKEY = bytes.fromhex("0279BE667EF9DCBBAC55A06295CE870B07029BFCDB2DCE28D959F2815B16F81798")
BIP173_HASH160 = "751e76e8199196d454941c45d1b3a323f1433bd6"
BIP173_P2WPKH = "bc1qw508d6qejxtdg4y5r3zarvary0c5xw7kv8f3t4"


def _hashlib_ripemd160():
    try:
        hashlib.new("ripemd160")
    except ValueError:
        return None
    return lambda data: hashlib.new("ripemd160", data).digest()


class Ripemd160Tests(unittest.TestCase):
    def test_official_vectors(self) -> None:
        for message, expected in RIPEMD160_VECTORS.items():
            with self.subTest(length=len(message)):
                self.assertEqual(ripemd160(message).hex(), expected)

    def test_matches_openssl_when_available(self) -> None:
        reference = _hashlib_ripemd160()
        if reference is None:
            self.skipTest("本環境 OpenSSL 不提供 RIPEMD-160")
        for length in list(range(0, 130)) + [1000, 4096]:
            data = os.urandom(length)
            with self.subTest(length=length):
                self.assertEqual(ripemd160(data), reference(data))


class Bech32Tests(unittest.TestCase):
    def test_bip173_hash160_and_encoding(self) -> None:
        digest = hash160(BIP173_PUBKEY)
        self.assertEqual(digest.hex(), BIP173_HASH160)
        encoded = bech32.encode("bc", [0] + bech32.convertbits(digest, 8, 5, True))
        self.assertEqual(encoded, BIP173_P2WPKH)

    def test_bip173_valid_lowercase_strings(self) -> None:
        for value in (
            "a12uel5l",
            "abcdef1qpzry9x8gf2tvdw0s3jn54khce6mua7lmqqqxw",
            "split1checkupstagehandshakeupstreamerranterredcaperred2y9e3w",
        ):
            with self.subTest(value=value):
                hrp, data = bech32.decode(value)
                self.assertEqual(bech32.encode(hrp, data), value)

    def test_rejections(self) -> None:
        for value in (
            "A12UEL5L",  # 大寫：BIP-173 允許，本規範拒絕
            "a12uEL5l",  # 大小寫混合
            "a1lqfn3a",  # Bech32m
            "a12uel5m",  # 校驗和錯誤
            "1nwldj5",  # 空 HRP
            "a1b2c3d4e5",  # 非 Bech32 字符
            "",
        ):
            with self.subTest(value=value), self.assertRaises(bech32.Bech32Error):
                bech32.decode(value)


class AddressTests(unittest.TestCase):
    def test_generated_address_shape_and_roundtrip(self) -> None:
        key = generate_account_key()
        self.assertTrue(key.address.startswith("guduu1"))
        self.assertEqual(len(key.address), 44)
        self.assertEqual(decode_address(key.address), hash160(key.public_key))
        self.assertTrue(is_account_address(key.address))

    def test_known_public_key_address(self) -> None:
        address = address_from_public_key(BIP173_PUBKEY)
        self.assertEqual(decode_address(address).hex(), BIP173_HASH160)
        self.assertEqual(address, encode_address(bytes.fromhex(BIP173_HASH160)))

    def test_rejects_other_prefix_wrong_length_and_bad_keys(self) -> None:
        payload = bytes.fromhex(BIP173_HASH160)
        cosmos = bech32.encode("cosmos", bech32.convertbits(payload, 8, 5, True))
        with self.assertRaises(AddressError):
            decode_address(cosmos)
        long_payload = bech32.encode("guduu", bech32.convertbits(b"\x01" * 32, 8, 5, True))
        with self.assertRaises(AddressError):
            decode_address(long_payload)
        self.assertFalse(is_account_address(long_payload))
        self.assertFalse(is_account_address(address_from_public_key(BIP173_PUBKEY).upper()))
        for bad in (b"\x04" + b"\x00" * 32, b"\x02" * 32, b""):
            with self.subTest(length=len(bad)), self.assertRaises(AddressError):
                address_from_public_key(bad)


if __name__ == "__main__":
    unittest.main()
