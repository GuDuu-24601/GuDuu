# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Read the v1 public catalog from an operator-configured URL; never send credentials."""
import json
import re
from urllib.request import build_opener, ProxyHandler, HTTPRedirectHandler
from urllib.parse import urlsplit


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class PublishedModels:
    def __init__(self, url=None):
        self.url = url
        if url is not None:
            if not isinstance(url, str) or len(url) > 2048 or any(c.isspace() for c in url):
                raise ValueError('Invalid AI catalog URL')
            parsed = urlsplit(url)
            if (not parsed.hostname or parsed.username is not None or parsed.password is not None or parsed.query or parsed.fragment or
                    not (parsed.scheme == 'https' or (parsed.scheme == 'http' and parsed.hostname in {'127.0.0.1', '::1', 'localhost'}))):
                raise ValueError('AI catalog requires HTTPS or loopback HTTP')
            _ = parsed.port  # Accessing .port validates it: an invalid port raises ValueError here.

    def read(self):
        unavailable = {'catalog_available': False, 'platform_models': [], 'platform_default': '', 'platform_revision': ''}
        if not self.url:
            return unavailable
        try:
            opener = build_opener(ProxyHandler({}), NoRedirect())
            with opener.open(self.url, timeout=5) as response:
                raw = response.read(65537)
            if len(raw) > 65536:
                return unavailable
            data = json.loads(raw)
            if (not isinstance(data, dict) or data.get('version') != 1 or type(data.get('models')) is not list or
                    len(data['models']) > 100 or not isinstance(data.get('default_model'), str)):
                return unavailable
            models, ids = [], set()
            for model in data['models']:
                if (not isinstance(model, dict) or not isinstance(model.get('id'), str) or
                        not re.fullmatch('[a-zA-Z0-9_-]{1,64}', model['id']) or model['id'] in ids or
                        not isinstance(model.get('name'), str) or not 1 <= len(model['name'].strip()) <= 120 or
                        re.search(r'[\x00-\x1f\x7f\ud800-\udfff]', model['name'])):
                    return unavailable
                ids.add(model['id'])
                models.append({'id': model['id'], 'name': model['name']})
            if data['default_model'] and data['default_model'] not in ids:
                return unavailable
            if 'planning_models' in data:
                planning = data['planning_models']
                if (type(planning) is not list or len(planning) > 100 or
                        any(type(mid) is not str or mid not in ids for mid in planning) or len(set(planning)) != len(planning)):
                    return unavailable
                models = [dict(m, planning_available=m['id'] in planning) for m in models]
            revision = data.get('revision', '')
            if not isinstance(revision, str) or not re.fullmatch('[a-f0-9]{32}', revision):
                revision = ''
            return {'catalog_available': True, 'platform_models': models, 'platform_default': data['default_model'], 'platform_revision': revision}
        except (OSError, ValueError, TypeError):
            return unavailable
