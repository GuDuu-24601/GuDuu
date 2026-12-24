# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Terminal catalog and independent add-on credits; purchases remain closed."""
import hashlib
import json
import os
import re
from guduu_personal.terminal import terminal_premium
from pathlib import Path


def catalog():
    path = os.environ.get('PERSONAL_TERMINAL_CATALOG')
    rows = json.loads(Path(path).read_text()) if path else []
    if type(rows) is not list or len(rows) > 40:
        raise ValueError('MODEL_CATALOG_UNAVAILABLE')
    seen = {'auto'}
    for row in rows:
        if type(row) is not dict or set(row) != {'id', 'label', 'source', 'enabled', 'rate_note'}:
            raise ValueError('MODEL_CATALOG_UNAVAILABLE')
        if any(type(row[k]) is not str or not row[k].strip() or len(row[k]) > n for k, n in [('id',128),('label',100),('rate_note',300)]):
            raise ValueError('MODEL_CATALOG_UNAVAILABLE')
        if not re.fullmatch(r'[a-zA-Z0-9_.:-]+', row['id']) or row['id'] in seen or row['source'] not in ('subscription','premium') or type(row['enabled']) is not bool:
            raise ValueError('MODEL_CATALOG_UNAVAILABLE')
        seen.add(row['id'])
    revision = hashlib.sha256(json.dumps(rows,sort_keys=True).encode()).hexdigest()
    return revision, [{'id':'auto','label':'Auto','source':'subscription','enabled':True,'rate_note':''}] + rows


def selection(app, value):
    if type(value) is not dict or set(value) != {'model','source','catalog_revision'} or any(type(x) is not str for x in value.values()):
        raise app.Rejected('INVALID_REQUEST')
    revision, rows = catalog()
    if value['catalog_revision'] != revision:
        raise app.Rejected('MODEL_CATALOG_CHANGED',409)
    row = next((r for r in rows if r['id'] == value['model']), None)
    if not row or row['source'] != value['source'] or not row['enabled']:
        raise app.Rejected('MODEL_UNAVAILABLE',409)
    if row['source'] == 'premium' and not terminal_premium.enabled():
        raise app.Rejected('MODEL_ADDON_NOT_READY',409)
    return row


def balance(c, actor):
    # Separate namespace, never derived from subscriptions or legacy pool grants.
    c.execute('CREATE TABLE IF NOT EXISTS personal_model_addon_accounts (actor TEXT PRIMARY KEY, available_units INTEGER NOT NULL CHECK(available_units>=0), held_units INTEGER NOT NULL CHECK(held_units>=0), spent_units INTEGER NOT NULL CHECK(spent_units>=0))')
    row = c.execute('SELECT available_units,held_units,spent_units FROM personal_model_addon_accounts WHERE actor=?',(actor,)).fetchone()
    units = dict(row) if row else dict(available_units=0,held_units=0,spent_units=0)
    if any(type(v) is not int or v < 0 for v in units.values()):raise ValueError('Invalid add-on balance')
    return {'available':units['available_units']/1_000_000,'held':units['held_units']/1_000_000,'spent':units['spent_units']/1_000_000,'expires_at':None,'purchase_enabled':False,'execution_enabled':terminal_premium.enabled(),'status':'ready' if terminal_premium.enabled() else 'not_open','packages':[]}


def handle(app, actor, body):
    action = body.get('action')
    if action not in ('terminal_options','terminal_usage','model_addon_status','model_addon_checkout') or set(body) != ({'action','revision','task'} if action == 'terminal_usage' else {'action','revision'}):
        raise app.Rejected('INVALID_REQUEST')
    with app.database() as c:
        account = app.account(c,actor)
        if account['revision'] != body['revision']:raise app.Rejected('CHANGED',409)
        if action == 'model_addon_checkout':raise app.Rejected('MODEL_ADDON_PURCHASE_UNAVAILABLE',409)
        if action == 'terminal_usage':
            task = body['task']
            if type(task) is not str or not re.fullmatch(r'[a-f0-9]{32}', task):raise app.Rejected('INVALID_REQUEST')
            premium_spent = premium_held = 0
            if c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='personal_model_addon_calls'").fetchone():
                row = c.execute("SELECT coalesce(sum(charged),0) spent, coalesce(sum(CASE WHEN status IN ('reserved','unknown') THEN reserved ELSE 0 END),0) held FROM personal_model_addon_calls WHERE actor=? AND task=?", (actor,task)).fetchone()
                premium_spent, premium_held = row['spent'], row['held']
            from guduu_personal.terminal import local_coding
            store = local_coding.budget_store(app,actor)
            with store.tx() as ledger:
                spent, held = store._task_spend(ledger,actor,task)
            return {'terminal_usage':{'task':task,'subscription_spent':spent/1_000_000,'subscription_held':held/1_000_000,'premium_spent':premium_spent/1_000_000,'premium_held':premium_held/1_000_000}}
        wallet = balance(c,actor)
        if action == 'model_addon_status':return {'model_addon':wallet}
        revision, rows = catalog()
        models = [dict(r, available=r['enabled'] and (r['source']=='subscription' or terminal_premium.enabled()), reason='not_open' if r['source']=='premium' and not terminal_premium.enabled() else '' if r['enabled'] else 'unavailable') for r in rows]
        membership = app.membership_projection(c,actor)
    return {'terminal_options':{'catalog_revision':revision,'models':models,'subscription_available':membership['available'] if membership else None,'gift':membership.get('gift') if membership else None,'premium':wallet}}
