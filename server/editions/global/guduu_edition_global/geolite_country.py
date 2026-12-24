# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Country lookup from a MaxMind GeoLite2 or GeoIP2 Country database file.

The database stays on this server: no address is sent to a third party. MaxMind
publishes new GeoLite2 releases twice a week and its licence requires using
current data, so the operator keeps the file updated (for example geoipupdate)
and restarts the service. A file older than MAX_AGE_DAYS is refused at start.
"""
import time

import maxminddb

MAX_AGE_DAYS = 45


def open_country_lookup(path, *, now=None):
    reader = maxminddb.open_database(path, maxminddb.MODE_MEMORY)
    metadata = reader.metadata()
    if 'Country' not in metadata.database_type:
        reader.close()
        raise ValueError('Not a country database')
    age = (now if now is not None else time.time()) - metadata.build_epoch
    if age > MAX_AGE_DAYS * 86400:
        reader.close()
        raise ValueError('Country database is older than %d days' % MAX_AGE_DAYS)

    def lookup(address):
        record = reader.get(address)
        if not isinstance(record, dict):
            return None
        # Only where the address is used, not where its network is registered.
        country = record.get('country') or {}
        code = country.get('iso_code') if isinstance(country, dict) else None
        return code if isinstance(code, str) else None
    return lookup
