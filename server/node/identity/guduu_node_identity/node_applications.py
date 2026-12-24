# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Public application entries are navigation metadata, never authorization."""
import re
from .settings import SettingsError


def validate_applications(raw, capabilities):
    if not isinstance(raw, list) or len(raw) > 32:
        raise SettingsError('Invalid node applications')
    result, ids = [], set()
    for item in raw:
        if (not isinstance(item, dict) or set(item) != {'id', 'name', 'kind', 'path', 'capability'} or
                not isinstance(item['id'], str) or not re.fullmatch(r'[a-z][a-z0-9-]{0,47}', item['id']) or
                item['id'] in ids or item['kind'] not in ('app', 'agent') or
                not isinstance(item['name'], str) or not 1 <= len(item['name'].strip()) <= 64 or
                re.search(r'[\x00-\x1f\x7f]', item['name']) or
                not isinstance(item['path'], str) or len(item['path']) > 256 or
                not re.fullmatch(r'/apps/[a-zA-Z0-9_-]+(?:/[a-zA-Z0-9_-]+)*/?', item['path']) or
                item['capability'] not in capabilities):
            raise SettingsError('Invalid node application entry')
        ids.add(item['id'])
        result.append(dict(item))
    return result
