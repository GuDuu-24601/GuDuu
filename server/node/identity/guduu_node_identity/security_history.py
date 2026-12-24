# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Owner-only projection of confirmed Identity events, without private diagnostics."""
import re
from datetime import datetime, timezone

from flask import url_for, Blueprint, jsonify, redirect, request
from sqlalchemy import select

from .schema import event

KINDS = {'register': '創建帳戶', 'login': '登錄', 'logout': '退出登錄'}


def history(engine, address, before=None):
    if before is not None and (not isinstance(before, str) or
            not re.fullmatch(r'[1-9][0-9]{0,17}', before)):
        raise ValueError('Invalid cursor')
    query = select(event.c.id, event.c.kind, event.c.ok, event.c.created_at).where(
        event.c.subject == address, event.c.kind.in_(KINDS))
    if before is not None: query = query.where(event.c.id < int(before))
    with engine.connect() as conn:
        rows = conn.execute(query.order_by(event.c.id.desc()).limit(51)).mappings().all()
    return {'rows': [dict(row) for row in rows[:50]],
            'next': str(rows[49]['id']) if len(rows) > 50 else None}


def blueprint(engine, *, current_address, page):
    bp = Blueprint('security_history', __name__)

    @bp.get('/account/security')
    @bp.get('/account/security.json')
    def read():
        address = current_address()
        is_json = request.path.endswith('.json')
        def failure(code, status):
            if is_json: return jsonify({'error': code}), status
            return page('security_history.html', status=status, history=None, failed=True)
        if address is None:
            return (jsonify({'error': 'LOGIN_REQUIRED'}), 401) if is_json else redirect(url_for('login_form'))
        if set(request.args) - {'before'} or len(request.args.getlist('before')) > 1:
            return failure('INVALID_REQUEST', 400)
        try:
            result = history(engine, address, request.args.get('before'))
        except ValueError:
            return failure('INVALID_REQUEST', 400)
        except Exception:
            return failure('SECURITY_HISTORY_UNAVAILABLE', 503)
        if current_address() != address:
            return failure('LOGIN_REQUIRED', 401)
        if is_json: return jsonify(result)
        for row in result['rows']:
            row['label'] = KINDS[row['kind']]
            row['date'] = datetime.fromtimestamp(row['created_at'], timezone.utc).strftime('%Y-%m-%d %H:%M UTC')
        return page('security_history.html', history=result)

    return bp
