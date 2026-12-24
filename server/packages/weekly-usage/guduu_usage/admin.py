# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Signed policy and usage accounting administration. No chat history or top-ups."""
import hashlib
import hmac
import json
import re
import time
from pathlib import Path

from flask import jsonify, request
from .journal import UsageError, policy

PATHS = {'personal':'/personal-ai/internal/weekly-policy/v1',
         'organization':'/organizations/internal/weekly-policy/v1'}
DOMAIN = 'guduu-weekly-policy-v1'


def mount(app, journal_for, config_path, *, scope, budget_reader=None, free_admin=None, catalog_admin=None, stripe_credentials_admin=None):
    if scope not in PATHS:raise ValueError('Invalid usage scope')
    path=PATHS[scope]
    @app.post(path, endpoint='weekly_policy_'+scope)
    def weekly_policy():
        # A browser session is never sufficient for this machine-only route.
        if not config_path or request.headers.get('Origin') or request.headers.get('Cookie') or request.args or not request.is_json or request.content_length is None or request.content_length>32768:
            return jsonify(error='FORBIDDEN'), 403
        try:
            config_file=Path(config_path)
            if not config_file.is_absolute() or config_file.is_symlink() or config_file.stat().st_mode & 0o077:
                raise ValueError()
            config = json.loads(config_file.read_text())
            secret = bytes.fromhex(config['secret'])
            if len(secret) != 32:
                raise ValueError()
            raw = request.get_data(cache=True)
            timestamp = request.headers.get('X-GuDuu-Usage-Time', '')
            nonce = request.headers.get('X-GuDuu-Usage-Nonce', '')
            signature = request.headers.get('X-GuDuu-Usage-Signature', '')
            if not re.fullmatch(r'\d{10}', timestamp) or abs(time.time() - int(timestamp)) > 60 or not re.fullmatch('[a-f0-9]{32}', nonce):
                raise ValueError()
            signed = '\n'.join([DOMAIN, config['audience'], 'POST', path,
                                timestamp, nonce, hashlib.sha256(raw).hexdigest()])
            if not hmac.compare_digest(hmac.new(secret, signed.encode(), hashlib.sha256).hexdigest(), signature):
                raise ValueError()
        except (OSError, ValueError, KeyError, TypeError):
            return jsonify(error='FORBIDDEN'), 403
        try:
            body = json.loads(raw)
            if type(body) is not dict or body.get('source') not in ('platform', 'custom') or body.get('action') not in ('read', 'save', 'read_records', 'reconcile', 'read_budget', 'read_free', 'save_free', 'read_catalog', 'save_catalog', 'read_stripe_credentials', 'save_stripe_credentials'):
                raise UsageError('INVALID_REQUEST')
            expected = {'action', 'source', 'administrator'}
            if body['action'] in ('save','save_free','save_catalog'):expected |= {'revision', 'policy', 'consent'}
            if body['action'] == 'save_stripe_credentials':expected |= {'revision', 'fields', 'consent'}
            if body['action'] == 'read_records':
                expected |= {'before'}
                if 'status' in body:expected |= {'status'}
            if body['action'] == 'read_budget':expected |= {'owner','before'}
            if body['action'] == 'reconcile':expected |= {'change'}
            if set(body) != expected or type(body['administrator']) is not str or not re.fullmatch('[0-9]{1,20}', body['administrator']):
                raise UsageError('INVALID_REQUEST')
            if body['action']=='read_budget' and (scope!='personal' or budget_reader is None or config.get('budget_read') is not True):
                return jsonify(error='BUDGET_READ_NOT_ENABLED'),403
            if body['action'] in ('read_free','save_free') and (scope!='personal' or body['source']!='platform' or free_admin is None or config.get('free_policy_admin') is not True):
                return jsonify(error='FREE_ADMIN_NOT_ENABLED'),403
            if body['action'] in ('read_catalog','save_catalog') and (scope!='personal' or body['source']!='platform' or catalog_admin is None or config.get('free_policy_admin') is not True):
                return jsonify(error='CATALOG_ADMIN_NOT_ENABLED'),403
            if body['action'] in ('read_stripe_credentials','save_stripe_credentials') and (scope!='personal' or body['source']!='platform' or stripe_credentials_admin is None or config.get('stripe_credentials_admin') is not True):
                return jsonify(error='STRIPE_ADMIN_NOT_ENABLED'),403
            journal = journal_for(body['source'])
            # The nonce claim is committed before policy mutation, across workers.
            with journal.transaction() as c:
                c.execute('DELETE FROM usage_admin_nonces WHERE expires < ?', (time.time(),))
                if c.execute('SELECT 1 FROM usage_admin_nonces WHERE nonce=?', (nonce,)).fetchone():
                    raise UsageError('REPLAYED_REQUEST')
                c.execute('INSERT INTO usage_admin_nonces VALUES (?,?)', (nonce, time.time() + 120))
            if body['action'] in ('read_stripe_credentials','save_stripe_credentials'):
                return jsonify(scope=scope,source=body['source'],stripe=stripe_credentials_admin(body['action'],body))
            if body['action'] in ('read_catalog','save_catalog'):
                return jsonify(scope=scope,source=body['source'],catalog=catalog_admin(body['action'],body))
            if body['action'] in ('read_free','save_free'):
                return jsonify(scope=scope,source=body['source'],free=free_admin(body['action'],body))
            if body['action'] == 'read_records':
                return jsonify(scope=scope, source=body['source'], **journal.accounting(scope, body['before'], status=body.get('status','all')))
            if body['action'] == 'read_budget':
                return jsonify(scope=scope,source=body['source'],budget=budget_reader(journal,body['source'],body['owner'],body['before']))
            if body['action'] == 'reconcile':
                if type(body['change']) is not dict:raise UsageError('INVALID_REQUEST')
                return jsonify(scope=scope, source=body['source'], record=journal.reconcile(scope, body['change'], body['administrator']))
            if body['action'] == 'save':
                if body['consent'] is not True or type(body['revision']) is not str:
                    raise UsageError('INVALID_REQUEST')
                journal.configure(scope, policy(body['policy']), body['revision'], body['administrator'])
            with journal.transaction() as c:
                revision, value = journal.get_policy(scope, c)
            return jsonify(scope=scope, source=body['source'], revision=revision,
                           policy=value, week_timezone='UTC', week_start='monday',
                           applies_to='new_reservations', membership=False)
        except (ValueError, KeyError, TypeError, UsageError) as exc:
            conflict = str(exc) in ('POLICY_CHANGED', 'RECONCILIATION_CHANGED', 'DUPLICATE_RECEIPT', 'RESERVATION_NOT_FOUND')
            return jsonify(error=str(exc) if conflict else 'INVALID_REQUEST'), 409 if conflict else 400
