# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""A managed operator pin cannot be broadened by account configuration."""
import os
import unittest
from unittest.mock import patch
from platform_endpoint import approved_endpoint

class EndpointTests(unittest.TestCase):
    def test_operator_pin_requires_exact_https_api(self):
        endpoint='https://cloud.example.org/api/personal-dialogue/v1'
        with patch.dict(os.environ,{'PERSONAL_PLATFORM_ENDPOINT':endpoint}):
            self.assertTrue(approved_endpoint(endpoint))
            for candidate in (endpoint+'/',endpoint+'?key=x',endpoint.replace('https:','http:'),endpoint.replace('cloud.','evil.'),endpoint.replace('://','://user:pass@')):
                self.assertFalse(approved_endpoint(candidate))

    def test_invalid_operator_pin_is_not_an_allowlist_bypass(self):
        for endpoint in ('http://localhost/api/personal-dialogue/v1','https://example.org/anything','https://example.org/api/personal-dialogue/v1?x=1'):
            with patch.dict(os.environ,{'PERSONAL_PLATFORM_ENDPOINT':endpoint}):
                self.assertFalse(approved_endpoint(endpoint))
