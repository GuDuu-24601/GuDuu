# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Optional sign-in refusal for countries the operator lists.

The operator, advised by counsel, decides which countries are listed; this module
ships no list. A trusted host supplies the country lookup. An address the lookup
cannot place (private ranges, unknown networks) is allowed: this is one layer of
reasonable measures, alongside the payment card country, and a VPN can defeat it.
"""
import re

ENDPOINTS = frozenset(('login_submit', 'resend_code', 'verify_submit', 'federation_start', 'social_start', 'authorize'))
_COUNTRY = re.compile(r'[A-Z]{2}')


def configuration(value):
    """Validated setting, or None when the feature is off."""
    if value is None:
        return None
    if type(value) is not dict or set(value) != {'country_database', 'blocked_countries'}:
        raise ValueError('region_gate needs exactly country_database and blocked_countries')
    path, countries = value['country_database'], value['blocked_countries']
    if type(path) is not str or not path.startswith('/'):
        raise ValueError('region_gate.country_database must be an absolute path')
    if (type(countries) is not list or not 1 <= len(countries) <= 250 or len(set(countries)) != len(countries)
            or any(type(c) is not str or not _COUNTRY.fullmatch(c) for c in countries)):
        raise ValueError('region_gate.blocked_countries must list distinct two-letter country codes')
    return {'country_database': path, 'blocked_countries': frozenset(countries)}


class RegionGate:
    def __init__(self, lookup, blocked_countries):
        self.lookup, self.blocked = lookup, frozenset(blocked_countries)

    def refused(self, address):
        """The listed country an address resolves to, else None."""
        try:
            country = self.lookup(address) if address else None
        except ValueError:
            # Not an IP address; the proxy configuration is wrong, not the user.
            return None
        return country if country in self.blocked else None
