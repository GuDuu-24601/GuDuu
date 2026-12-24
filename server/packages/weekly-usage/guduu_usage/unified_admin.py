# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Opt-in v1 unified accounting transport. Financial reads are strictly read-only.

Replay nonces use an explicitly provisioned, separate security database; they
never touch a usage ledger or invoke a legacy journal factory.
"""
import hashlib
import hmac
import json
import os
from pathlib import Path
import re
import sqlite3
import time
from flask import jsonify, request
from .journal import UsageError

PATH = '/personal-ai/internal/unified-accounting/v1'
DOMAIN = 'guduu-unified-accounting-v1'
ACTIONS = ('unified_records', 'unified_record', 'unified_preview', 'unified_reconcile')


def install_security(path):
    """Create the replay-nonce database owner-only (0600), never via a symlink."""
    path=Path(path)
    if path.is_symlink():
        raise ValueError('nonce database must not be a symlink')
    os.close(os.open(path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600))
    path.chmod(0o600)
    c=sqlite3.connect(path)
    try:
        c.execute('CREATE TABLE IF NOT EXISTS nonces(nonce TEXT PRIMARY KEY,expires INTEGER NOT NULL)')
        c.commit()
    finally:
        c.close()


def mount(app, config_path, nonce_path, handler, *, scope='personal'):
    @app.post(PATH, endpoint='unified_accounting')
    def dispatch():
        if not config_path or scope != 'personal' or handler is None or request.headers.get('Origin') or request.headers.get('Cookie') or request.args or not request.is_json or request.content_length is None or not 0 < request.content_length <= 32768:
            return jsonify(error='FORBIDDEN'),403
        try:
            cfg_path=Path(config_path)
            if not cfg_path.is_absolute() or cfg_path.is_symlink() or cfg_path.stat().st_mode & 0o077:
                raise ValueError()
            cfg=json.loads(cfg_path.read_text())
            if cfg.get('unified_accounting') is not True:
                return jsonify(error='ACCOUNTING_NOT_ENABLED'),403
            key=bytes.fromhex(cfg['secret']);raw=request.get_data(cache=True)
            stamp=request.headers.get('X-GuDuu-Usage-Time','');nonce=request.headers.get('X-GuDuu-Usage-Nonce','')
            if len(key)!=32 or not re.fullmatch('[0-9]{10}',stamp) or abs(time.time()-int(stamp))>60 or not re.fullmatch('[a-f0-9]{32}',nonce):raise ValueError()
            message='\n'.join([DOMAIN,cfg['audience'],'POST',PATH,stamp,nonce,hashlib.sha256(raw).hexdigest()])
            signature=request.headers.get('X-GuDuu-Usage-Signature','')
            if not hmac.compare_digest(hmac.new(key,message.encode(),hashlib.sha256).hexdigest(),signature):raise ValueError()
        except (OSError,ValueError,KeyError,TypeError):
            return jsonify(error='FORBIDDEN'),403
        try:
            body=json.loads(raw)
            if type(body) is not dict or body.get('action') not in ACTIONS:raise UsageError('INVALID_REQUEST')
            expected={'action','administrator','ledger','scope','source','owner'}
            expected |= {'before','status'} if body['action']=='unified_records' else {'id'} if body['action']=='unified_record' else {'change'}
            if set(body)!=expected or (body['ledger'],body['scope'],body['source'])!=('unified','personal','platform') or type(body['administrator']) is not str or not re.fullmatch('[0-9]{1,20}',body['administrator']) or type(body['owner']) is not str or not re.fullmatch('[a-f0-9]{64}',body['owner']):raise UsageError('INVALID_REQUEST')
            if body['action'] in ('unified_preview','unified_reconcile') and (type(body['change']) is not dict or body['change'].get('owner')!=body['owner']):raise UsageError('INVALID_REQUEST')
            auth_path=Path(nonce_path)
            if not auth_path.is_file() or auth_path.is_symlink() or auth_path.stat().st_mode & 0o077:raise UsageError('ACCOUNTING_NOT_INITIALIZED')
            c=sqlite3.connect(auth_path.resolve().as_uri()+'?mode=rw',uri=True,timeout=5)
            try:
                c.execute('BEGIN IMMEDIATE')
                c.execute('DELETE FROM nonces WHERE expires<?',(time.time(),))
                if c.execute('SELECT 1 FROM nonces WHERE nonce=?',(nonce,)).fetchone():raise UsageError('REPLAYED_REQUEST')
                c.execute('INSERT INTO nonces VALUES(?,?)',(nonce,time.time()+120));c.commit()
            finally:
                c.close()
            return jsonify(handler(body['action'],body))
        except UsageError as exc:
            code=str(exc)
            conflict=code in ('RECONCILIATION_CHANGED','DUPLICATE_RECEIPT','RESERVATION_NOT_FOUND')
            return jsonify(error=code),409 if conflict else 503 if code=='ACCOUNTING_NOT_INITIALIZED' else 400
        except (sqlite3.Error,ValueError,TypeError,KeyError,OSError):
            return jsonify(error='ACCOUNTING_UNAVAILABLE'),503
