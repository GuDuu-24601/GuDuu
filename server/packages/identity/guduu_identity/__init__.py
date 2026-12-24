# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""GuDuu identity core: addresses, keys, custody encryption, verification codes, and identity documents (pure logic without networking or storage)."""

from .address import (
    ACCOUNT_HRP,
    AddressError,
    address_from_public_key,
    decode_address,
    encode_address,
    hash160,
    is_account_address,
)
from .codes import CodeError, challenge_key, code_digest, code_matches, generate_code, normalize_email
from .document import DocumentError, IdentityDocument
from .keys import (
    AccountKey,
    CustodialKeyring,
    CustodyError,
    SealedKey,
    account_key_from_private,
    generate_account_key,
    load_master_key,
)

__all__ = [
    "ACCOUNT_HRP",
    "AccountKey",
    "AddressError",
    "CodeError",
    "CustodialKeyring",
    "CustodyError",
    "DocumentError",
    "IdentityDocument",
    "SealedKey",
    "account_key_from_private",
    "address_from_public_key",
    "challenge_key",
    "code_digest",
    "code_matches",
    "decode_address",
    "encode_address",
    "generate_account_key",
    "generate_code",
    "hash160",
    "is_account_address",
    "load_master_key",
    "normalize_email",
]
