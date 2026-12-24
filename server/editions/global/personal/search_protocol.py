# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Provider search receipt vocabulary, shared without journal or network access."""
VERSION = 'vertex-search-list-20261116-v1'
PRICES = {'claude_web_search': 10_000_000, 'google_search': 14_000_000}

def observation(provider, count, *, reported):
    if provider not in PRICES:
        raise ValueError('SEARCH_PROVIDER_INVALID')
    if count is not None and (type(count) is not int or not 0 <= count <= 1000):
        raise ValueError('SEARCH_USAGE_INVALID')
    return {'provider': provider, 'count': count,
            'count_basis': 'provider_receipt' if reported else 'returned_queries',
            'status': 'observed' if count is not None else 'unknown',
            'rate_version': VERSION, 'unit': 'usd_nanodollar',
            'list_price_per_query': PRICES[provider],
            'estimated_list_cost': None if count is None else count * PRICES[provider],
            'invoice_cost': None, 'user_search_charge': 0,
            'funding': 'platform_sponsored', 'discounts_applied': False}
