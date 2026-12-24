# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Optional hold on paid entitlements by the country that issued the paying card.

Off unless PERSONAL_REGION_POLICY names a JSON file. The operator, advised by
counsel, lists the countries; this module ships no list. A held payment grants
nothing: the period is recorded as revoked and a hold row records why. Money is
never moved here; refunding a held payment is a separate operator decision.
"""
import json
import os
import re
import time
from pathlib import Path

_COUNTRY = re.compile(r'[A-Z]{2}')


def load():
    path = os.environ.get('PERSONAL_REGION_POLICY')
    if not path:
        return None
    value = json.loads(Path(path).read_text())
    if type(value) is not dict or set(value) != {'blocked_card_countries', 'missing_card_country'}:
        raise ValueError('INVALID_REGION_POLICY')
    countries = value['blocked_card_countries']
    if (type(countries) is not list or not 1 <= len(countries) <= 250 or len(set(countries)) != len(countries)
            or any(type(c) is not str or not _COUNTRY.fullmatch(c) for c in countries)):
        raise ValueError('INVALID_REGION_POLICY')
    if value['missing_card_country'] not in ('hold', 'allow'):
        raise ValueError('INVALID_REGION_POLICY')
    return {'blocked': frozenset(countries), 'missing': value['missing_card_country']}


def decision(policy, charge):
    """(reason, country) when the charge must be held, else None."""
    if policy is None:
        return None
    card = ((charge.get('payment_method_details') or {}).get('card') or {})
    country = card.get('country')
    if type(country) is not str or not _COUNTRY.fullmatch(country):
        return ('card_country_missing', '') if policy['missing'] == 'hold' else None
    return ('card_country_listed', country) if country in policy['blocked'] else None


def hold(db, owner, charge, invoice, reason, country, *, founder_order=None):
    """Block the invoice's entitlement and keep the evidence, in one transaction."""
    with db.tx() as c:
        c.execute('CREATE TABLE IF NOT EXISTS region_holds(charge TEXT PRIMARY KEY, invoice TEXT NOT NULL, owner TEXT NOT NULL, reason TEXT NOT NULL, country TEXT NOT NULL, created INTEGER NOT NULL)')
        c.execute('INSERT OR IGNORE INTO blocked_invoices VALUES(?)', (invoice,))
        c.execute("UPDATE paid_periods SET status='revoked' WHERE invoice=?", (invoice,))
        if founder_order is not None:
            # Founder periods use synthetic invoices; revoke the source and all its
            # periods with the hold, without changing unrelated orders or money.
            c.execute("UPDATE sandbox_founders SET status='revoked' WHERE order_id=? AND owner=?", (founder_order, owner))
            c.execute("UPDATE paid_periods SET status='revoked' WHERE subscription=? AND owner=?", ('founder_' + founder_order, owner))
        c.execute('INSERT OR IGNORE INTO region_holds VALUES(?,?,?,?,?,?)',
                  (charge['id'], invoice, owner, reason, country, int(time.time())))


def held(db, owner):
    """Whether the owner has a payment held for region review."""
    import sqlite3
    c = sqlite3.connect(Path(db.path).resolve().as_uri() + '?mode=ro', uri=True, timeout=10)
    try:
        if not c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='region_holds'").fetchone():
            return False
        return bool(c.execute('SELECT 1 FROM region_holds WHERE owner=? LIMIT 1', (owner,)).fetchone())
    finally:
        c.close()


def check_and_hold(db, owner, charge, invoice, *, founder_order=None):
    """Apply the configured policy to one verified charge. True when it was held."""
    found = decision(load(), charge)
    if found is None:
        return False
    hold(db, owner, charge, invoice, *found, founder_order=founder_order)
    return True
