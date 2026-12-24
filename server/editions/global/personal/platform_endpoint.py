# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Operator-pinned platform endpoint; user input cannot select a gateway."""
import os
import re
from urllib.parse import urlsplit

LEGACY_ENDPOINT = 'https://admin.staging.example.com/api/personal-dialogue/v1'

def approved_endpoint(value):
    expected = os.environ.get('PERSONAL_PLATFORM_ENDPOINT', LEGACY_ENDPOINT)
    if not isinstance(value, str) or value != expected:
        return False
    try:
        url = urlsplit(expected)
        return (url.scheme == 'https' and bool(url.hostname) and not url.username
                and not url.password and url.port in (None, 443)
                and bool(re.fullmatch(r'/api/(?:oem-nodes/[a-z0-9][a-z0-9-]{0,62}/)?personal-dialogue/v1', url.path)) and not url.query and not url.fragment)
    except ValueError:
        return False
