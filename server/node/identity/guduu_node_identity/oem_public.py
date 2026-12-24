# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Serve public OEM brand/website snapshots written by cloud-agent.

Only allowlisted filenames under an absolute directory. Never serves smtp/ai secrets.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

from flask import Response

from .settings import SettingsError

_PUBLIC = {
    'oem-public-brand.json',
    'oem-public-website.json',
}


def validate_dir(value) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str) or not value or not os.path.isabs(value) or '\0' in value:
        raise SettingsError('oem_public_dir must be an absolute path')
    path = Path(value)
    if path.is_symlink() or not path.is_dir():
        raise SettingsError('oem_public_dir must be a real directory')
    return str(path)


def mount(app, directory: str) -> None:
    root = Path(validate_dir(directory))

    @app.get('/oem-public-brand.json')
    @app.get('/oem-public-website.json')
    def oem_public_file():
        from flask import request
        name = request.path.lstrip('/')
        if name not in _PUBLIC:
            return Response('{"error":"NOT_FOUND"}', status=404, mimetype='application/json')
        path = root / name
        if path.is_symlink() or not path.is_file():
            return Response('{"error":"OEM_PUBLIC_UNAVAILABLE"}', status=404, mimetype='application/json')
        try:
            raw = path.read_bytes()
            if len(raw) > 512_000:
                return Response('{"error":"OEM_PUBLIC_TOO_LARGE"}', status=404, mimetype='application/json')
            data = json.loads(raw.decode('utf-8'))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError, ValueError):
            return Response('{"error":"OEM_PUBLIC_INVALID"}', status=404, mimetype='application/json')
        if not isinstance(data, dict):
            return Response('{"error":"OEM_PUBLIC_INVALID"}', status=404, mimetype='application/json')
        # Fail closed if a private secret field ever appears in a "public" file.
        forbidden = {'password', 'api_key', 'smtp_password', 'install_key', 'token'}
        if forbidden & set(data) or (
            isinstance(data.get('website'), dict) and forbidden & set(data['website'])
        ):
            return Response('{"error":"OEM_PUBLIC_INVALID"}', status=404, mimetype='application/json')
        body = json.dumps(data, separators=(',', ':')).encode('utf-8')
        return Response(body, mimetype='application/json', headers={'Cache-Control': 'no-store'})
