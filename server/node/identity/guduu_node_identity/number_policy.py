# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Versioned number policy. Numbers are aliases, never authentication credentials."""
import re
from datetime import date

POLICY = 'guduu-number-v1'

def valid_number(value):
    return isinstance(value, str) and re.fullmatch(r'[1-9][0-9]{1,11}', value) is not None

def reserved_reason(number):
    if not valid_number(number):
        return 'invalid'
    if len(number) < 5:
        return 'short'
    if re.search(r'(\d)\1{2,}', number):
        return 'repeated_digit'
    for width in range(2, len(number) // 2 + 1):
        if len(number) % width == 0 and number[:width] * (len(number) // width) == number:
            return 'repeated_block'
    try:
        if len(number) == 6:
            date(2000 + int(number[:2]), int(number[2:4]), int(number[4:]))
            return 'birthday'
        if len(number) == 8 and 1900 <= int(number[:4]) <= 2099:
            date(int(number[:4]), int(number[4:6]), int(number[6:]))
            return 'birthday'
    except ValueError:
        pass
    return ''
