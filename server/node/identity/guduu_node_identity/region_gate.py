# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Optional sign-in refusal for countries the operator lists.

The operator, advised by counsel, decides which countries are listed; this module
ships no list. The country comes from a local database or from a header that the
node's own reverse proxy sets. An address neither can place (private ranges,
unknown networks) is allowed: this is one layer of reasonable measures, alongside
the payment card country, and a VPN can defeat it.
"""
import logging
import re

ENDPOINTS = frozenset(('login_submit', 'resend_code', 'verify_submit', 'federation_start', 'social_start', 'authorize'))
_COUNTRY = re.compile(r'[A-Z]{2}')
# The reverse proxy must remove this header from visitors and set it itself.
COUNTRY_HEADER = 'X-GuDuu-Country'
_log = logging.getLogger(__name__)


def configuration(value):
    """Validated setting, or None when the feature is off."""
    if value is None:
        return None
    if type(value) is not dict or set(value) not in ({'country_database', 'blocked_countries'},
                                                     {'country_from_proxy', 'blocked_countries'}):
        raise ValueError('region_gate needs blocked_countries and one of country_database or country_from_proxy')
    path, countries = value.get('country_database'), value['blocked_countries']
    if 'country_from_proxy' in value:
        if value['country_from_proxy'] is not True:
            raise ValueError('region_gate.country_from_proxy must be true')
    elif type(path) is not str or not path.startswith('/'):
        raise ValueError('region_gate.country_database must be an absolute path')
    if (type(countries) is not list or not 1 <= len(countries) <= 250 or len(set(countries)) != len(countries)
            or any(type(c) is not str or not _COUNTRY.fullmatch(c) for c in countries)):
        raise ValueError('region_gate.blocked_countries must list distinct two-letter country codes')
    return {'country_database': path, 'blocked_countries': frozenset(countries)}


class RegionGate:
    def __init__(self, lookup, blocked_countries):
        # Without a lookup the country is read from COUNTRY_HEADER.
        self.lookup, self.blocked = lookup, frozenset(blocked_countries)
        self._warned = False

    def refused(self, address, header=None):
        """The listed country a request comes from, else None."""
        if self.lookup is None:
            if not header and not self._warned:
                self._warned = True
                _log.warning('region gate: the proxy sent no %s; requests are allowed', COUNTRY_HEADER)
            return header if header in self.blocked else None
        try:
            country = self.lookup(address) if address else None
        except ValueError:
            # Not an IP address; the proxy configuration is wrong, not the user.
            return None
        return country if country in self.blocked else None
