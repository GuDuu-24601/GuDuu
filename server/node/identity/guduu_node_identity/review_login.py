# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Opt-in, expiring login proof for one pre-existing review identity.

The operator file contains a keyed digest, never the six-digit code. Its separate
challenge namespace prevents this proof from authorizing email/MFA management.
"""
from dataclasses import dataclass
import json
import re
import hmac

from guduu_identity import normalize_email
from .settings import SettingsError, read_secret_file

MAX_WINDOW = 14 * 24 * 3600


@dataclass(frozen=True)
class ReviewLogin:
    email: str
    address: str
    generation: str
    digest: str
    starts_at: int
    expires_at: int

    @classmethod
    def load(cls, path):
        try:
            value = json.loads(read_secret_file(path))
            if not isinstance(value, dict) or set(value) != set(cls.__dataclass_fields__):
                raise ValueError()
            result = cls(**value)
            if (normalize_email(result.email) != result.email
                    or not isinstance(result.address, str) or not 10 <= len(result.address) <= 256
                    or not isinstance(result.generation, str) or not re.fullmatch(r'[a-f0-9]{32}', result.generation)
                    or not isinstance(result.digest, str) or not re.fullmatch(r'[a-f0-9]{64}', result.digest)
                    or type(result.starts_at) is not int or type(result.expires_at) is not int
                    or not 0 < result.expires_at - result.starts_at <= MAX_WINDOW):
                raise ValueError()
            return result
        except (TypeError, ValueError, KeyError):
            raise SettingsError('Invalid dedicated review login configuration') from None

    def matches(self, email, account, now):
        return (self.starts_at <= now < self.expires_at and email == self.email
                and account is not None and account.status == 'active'
                and account.address == self.address and account.email == self.email)

    def challenge(self, key):
        value = 'review-login\0' + self.generation + '\0' + self.address + '\0' + self.email
        return hmac.digest(key, value.encode(), 'sha256').hex()
