# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Scoped weekly usage journal. No subscriptions, payment or model routing.

Integer units are a versioned service policy, not money or raw message counts.
A reservation is never silently converted to an estimated actual charge.
"""
from contextlib import contextmanager
from datetime import datetime, timezone, timedelta
import json
import hashlib
import sqlite3
import time
import uuid

DEFAULT = {'weekly_units':1000000,'input_weight':1,'output_weight':4,
           'cached_input_weight':1,'max_reserved_units':200000}

class UsageError(Exception):
    pass

def week_at(now):
    instant=datetime.fromtimestamp(now,timezone.utc)
    start=(instant-timedelta(days=instant.weekday())).replace(hour=0,minute=0,second=0,microsecond=0)
    return int(start.timestamp()),int((start+timedelta(days=7)).timestamp())

def policy(value):
    if type(value) is not dict or set(value)!=set(DEFAULT):raise UsageError('INVALID_POLICY')
    if any(type(v) is not int or v<0 or v>10**12 for v in value.values()):raise UsageError('INVALID_POLICY')
    if not 1<=value['max_reserved_units']<=value['weekly_units']:raise UsageError('INVALID_POLICY')
    if not 1<=value['input_weight']<=1000 or not 1<=value['output_weight']<=1000 or value['cached_input_weight']>value['input_weight']:raise UsageError('INVALID_POLICY')
    return dict(value)

def reported(value):
    if type(value) is not dict:return None
    input_count=value.get('prompt_tokens',value.get('input_tokens'))
    output_count=value.get('completion_tokens',value.get('output_tokens'))
    total=value.get('total_tokens')
    details=value.get('prompt_tokens_details')
    if details is None:details={}
    cached=details.get('cached_tokens',value.get('cached_input_tokens',0)) if type(details) is dict else None
    if any(type(v) is not int or not 0<=v<=10**9 for v in (input_count,output_count,total,cached)):return None
    if total!=input_count+output_count or cached>input_count:return None
    return {'input_tokens':input_count,'output_tokens':output_count,'cached_input_tokens':cached,'total_tokens':total}

class Journal:
    def __init__(self,path,clock=time.time):self.path,self.clock=path,clock

    def period(self):
        return week_at(self.clock())

    @contextmanager
    def transaction(self):
        c=sqlite3.connect(self.path,timeout=10);c.row_factory=sqlite3.Row
        c.execute('PRAGMA busy_timeout=10000');c.execute('BEGIN IMMEDIATE')
        try:yield c;c.commit()
        except BaseException:c.rollback();raise
        finally:c.close()

    def install(self):
        with self.transaction() as c:
            c.execute('CREATE TABLE IF NOT EXISTS usage_admin_nonces (nonce TEXT PRIMARY KEY, expires REAL NOT NULL)')
            c.execute('CREATE TABLE IF NOT EXISTS usage_policy (scope TEXT PRIMARY KEY, revision TEXT NOT NULL, document TEXT NOT NULL)')
            c.execute('CREATE TABLE IF NOT EXISTS usage_config_audit (id TEXT PRIMARY KEY, scope TEXT NOT NULL, administrator TEXT NOT NULL, previous TEXT, document TEXT NOT NULL, created REAL NOT NULL)')
            c.execute('''CREATE TABLE IF NOT EXISTS usage_calls (
                scope TEXT NOT NULL, owner TEXT NOT NULL, id TEXT NOT NULL, task TEXT NOT NULL,
                purpose TEXT NOT NULL, model TEXT NOT NULL, week INTEGER NOT NULL,
                policy_revision TEXT NOT NULL, policy TEXT NOT NULL, reserved INTEGER NOT NULL,
                charged INTEGER NOT NULL DEFAULT 0, status TEXT NOT NULL,
                usage TEXT, created REAL NOT NULL, updated REAL NOT NULL,
                PRIMARY KEY(scope,owner,id))''')
            c.execute('CREATE INDEX IF NOT EXISTS usage_week ON usage_calls(scope,owner,week)')
            c.execute('''CREATE TABLE IF NOT EXISTS usage_reconciliation (
                request_id TEXT PRIMARY KEY, scope TEXT NOT NULL, owner TEXT NOT NULL,
                call_id TEXT NOT NULL, administrator TEXT NOT NULL, action TEXT NOT NULL,
                fingerprint TEXT NOT NULL, reason TEXT NOT NULL, evidence_ref TEXT,
                evidence_sha256 TEXT, previous TEXT NOT NULL, result TEXT NOT NULL,
                created REAL NOT NULL)''')
            c.execute('CREATE UNIQUE INDEX IF NOT EXISTS usage_receipt_unique ON usage_reconciliation(scope,evidence_ref) WHERE evidence_ref IS NOT NULL')

    @staticmethod
    def scope(value):
        if value not in ('personal','organization'):raise UsageError('INVALID_SCOPE')
        return value

    def get_policy(self,scope,c):
        row=c.execute('SELECT * FROM usage_policy WHERE scope=?',(self.scope(scope),)).fetchone()
        return (row['revision'],policy(json.loads(row['document']))) if row else ('initial',dict(DEFAULT))

    def configure(self,scope,value,expected_revision,administrator):
        # The authenticated platform administrator must be supplied by the host.
        if not administrator:raise UsageError('ADMIN_REQUIRED')
        value=policy(value)
        with self.transaction() as c:
            revision,previous=self.get_policy(scope,c)
            if revision!=expected_revision:raise UsageError('POLICY_CHANGED')
            new=uuid.uuid4().hex
            c.execute('INSERT INTO usage_policy VALUES (?,?,?) ON CONFLICT(scope) DO UPDATE SET revision=excluded.revision,document=excluded.document',(scope,new,json.dumps(value)))
            c.execute('INSERT INTO usage_config_audit VALUES (?,?,?,?,?,?)',(new,scope,administrator,json.dumps(previous),json.dumps(value),self.clock()))
        return new

    def reserve_tokens(self,scope,owner,identity,task,purpose,model,input_bound,output_bound):
        if any(type(v) is not int or not 0<=v<=10**9 for v in (input_bound,output_bound)):
            raise UsageError('INVALID_RESERVATION')
        return self.reserve(scope,owner,identity,task,purpose,model,None,
                            token_bounds=(input_bound,output_bound))

    def reserve(self,scope,owner,identity,task,purpose,model,upper_units,*,token_bounds=None):
        self.scope(scope)
        if not all(type(v) is str and 0<len(v)<=256 for v in (owner,identity,task,purpose,model)):raise UsageError('INVALID_CALL')
        if token_bounds is None and (type(upper_units) is not int or upper_units<=0):raise UsageError('INVALID_RESERVATION')
        with self.transaction() as c:
            if c.execute('SELECT 1 FROM usage_calls WHERE scope=? AND owner=? AND id=?',(scope,owner,identity)).fetchone():raise UsageError('ALREADY_RESERVED')
            revision,p=self.get_policy(scope,c);now=self.clock();week,_=self.period()
            if token_bounds is not None:
                upper_units=token_bounds[0]*p['input_weight']+token_bounds[1]*p['output_weight']
            used=c.execute("SELECT coalesce(sum(charged+CASE WHEN status IN ('reserved','unknown') THEN reserved ELSE 0 END),0) FROM usage_calls WHERE scope=? AND owner=? AND week=?",(scope,owner,week)).fetchone()[0]
            if upper_units>p['max_reserved_units'] or used+upper_units>p['weekly_units']:raise UsageError('WEEKLY_BUDGET_EXCEEDED')
            c.execute('INSERT INTO usage_calls(scope,owner,id,task,purpose,model,week,policy_revision,policy,reserved,status,created,updated) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)',(scope,owner,identity,task,purpose,model,week,revision,json.dumps(p),upper_units,'reserved',now,now))

    def settle(self,scope,owner,identity,usage,*,not_dispatched=False):
        self.scope(scope);actual=reported(usage)
        with self.transaction() as c:
            row=c.execute('SELECT * FROM usage_calls WHERE scope=? AND owner=? AND id=?',(scope,owner,identity)).fetchone()
            if not row:raise UsageError('RESERVATION_NOT_FOUND')
            if row['status'] not in ('reserved','unknown'):
                previous=json.loads(row['usage']) if row['usage'] else None
                if previous!=actual or (row['status']=='released')!=bool(not_dispatched):
                    raise UsageError('SETTLEMENT_CHANGED')
                return
            if not_dispatched and (actual is not None or row['status']=='unknown'):
                raise UsageError('INVALID_RELEASE')
            # Unknown supplier results keep their hold; they are not billed as zero.
            if actual is None:
                status='released' if not_dispatched else 'unknown';charged=0
            else:
                p=json.loads(row['policy'])
                charged=(actual['input_tokens']-actual['cached_input_tokens'])*p['input_weight']+actual['cached_input_tokens']*p['cached_input_weight']+actual['output_tokens']*p['output_weight']
                status='settled' if charged<=row['reserved'] else 'overrun'
            c.execute('UPDATE usage_calls SET status=?,charged=?,usage=?,updated=? WHERE scope=? AND owner=? AND id=?',(status,charged,json.dumps(actual),self.clock(),scope,owner,identity))

    def read(self,scope,owner):
        self.scope(scope);week,end=self.period()
        with self.transaction() as c:
            revision,p=self.get_policy(scope,c)
            rows=[dict(r) for r in c.execute('SELECT id,task,purpose,model,status,reserved,charged,usage,created,updated FROM usage_calls WHERE scope=? AND owner=? AND week=? ORDER BY created DESC,id DESC LIMIT 200',(scope,owner,week))]
            total=c.execute("SELECT coalesce(sum(charged),0),coalesce(sum(CASE WHEN status IN ('reserved','unknown') THEN reserved ELSE 0 END),0),count(*) FROM usage_calls WHERE scope=? AND owner=? AND week=?",(scope,owner,week)).fetchone()
            known=[json.loads(r[0]) for r in c.execute('SELECT usage FROM usage_calls WHERE scope=? AND owner=? AND week=? AND usage IS NOT NULL AND usage != ?', (scope,owner,week,'null'))]
            unknown=c.execute("SELECT count(*) FROM usage_calls WHERE scope=? AND owner=? AND week=? AND status IN ('reserved','unknown','unknown_released')",(scope,owner,week)).fetchone()[0]
        for row in rows:row['usage']=json.loads(row['usage']) if row['usage'] else None
        return {'scope':scope,'week_start':week,'resets_at':end,'policy_revision':revision,'limit_units':p['weekly_units'],'used_units':total[0],'held_units':total[1],'remaining_units':max(0,p['weekly_units']-total[0]-total[1]),'total_calls':total[2],'unknown_calls':unknown,'reported_tokens':{k:sum(v[k] for v in known) for k in ('input_tokens','output_tokens','cached_input_tokens','total_tokens')},'calls':rows,'unit':'weighted_usage','coverage':'recorded_calls_only'}

    @staticmethod
    def accounting_record(row):
        value = dict(row)
        revision = hashlib.sha256(json.dumps(value, sort_keys=True, separators=(',', ':')).encode()).hexdigest()
        usage = json.loads(value['usage']) if value['usage'] else None
        return {k: value[k] for k in ('scope', 'owner', 'id', 'task', 'purpose', 'model', 'week', 'created', 'updated', 'status', 'reserved')} | {
            'revision': revision, 'usage': usage,
            'actual_units': value['charged'] if usage is not None else None,
            'held_units': value['reserved'] if value['status'] in ('reserved', 'unknown') else 0,
        }

    def accounting(self, scope, before=None, *, status="all"):
        self.scope(scope)
        if before is not None and (type(before) is not int or not 1 <= before <= 9223372036854775807):
            raise UsageError('INVALID_REQUEST')
        if status not in ('all','reserved','unknown','unknown_released','settled','overrun','released'):
            raise UsageError('INVALID_REQUEST')
        with self.transaction() as c:
            rows = list(c.execute("SELECT rowid AS cursor, * FROM usage_calls WHERE scope=? AND (? IS NULL OR rowid<?) AND (?='all' OR status=?) ORDER BY rowid DESC LIMIT 21", (scope, before, before,status,status)))
            records = []
            for raw in rows[:20]:
                row = dict(raw);row.pop('cursor')
                record = self.accounting_record(row)
                record['history'] = [dict(v) for v in c.execute('SELECT request_id,administrator,action,reason,evidence_ref,evidence_sha256,created FROM usage_reconciliation WHERE scope=? AND owner=? AND call_id=? ORDER BY created,request_id', (scope, row['owner'], row['id']))]
                records.append(record)
        return {'records': records, 'next_cursor': rows[19]['cursor'] if len(rows) > 20 else None}

    def reconcile(self, scope, data, administrator):
        """Explicit admin action; a released unknown remains unknown, never zero usage."""
        import re
        self.scope(scope)
        required = {'request_id', 'owner', 'id', 'revision', 'action', 'reason', 'consent'}
        action = data.get('action')
        if action == 'record_usage':required |= {'usage', 'evidence_ref', 'evidence_sha256'}
        if set(data) != required or action not in ('release_hold', 'record_usage') or data.get('consent') is not True:
            raise UsageError('INVALID_REQUEST')
        for key, pattern in (('request_id', r'[a-f0-9]{32}'), ('revision', r'[a-f0-9]{64}')):
            if type(data[key]) is not str or not re.fullmatch(pattern, data[key]):raise UsageError('INVALID_REQUEST')
        if any(type(data[k]) is not str or not 1 <= len(data[k]) <= 256 for k in ('owner', 'id')):
            raise UsageError('INVALID_REQUEST')
        if type(data['reason']) is not str or not 3 <= len(data['reason'].strip()) <= 500 or not administrator:
            raise UsageError('INVALID_REQUEST')
        actual = None
        if action == 'record_usage':
            actual = reported(data['usage'])
            if actual is None or type(data['evidence_ref']) is not str or not 3 <= len(data['evidence_ref'].strip()) <= 200 or type(data['evidence_sha256']) is not str or not re.fullmatch('[a-f0-9]{64}', data['evidence_sha256']):
                raise UsageError('INVALID_RECEIPT')
        fingerprint = hashlib.sha256(json.dumps(dict(data, administrator=administrator, scope=scope), sort_keys=True, separators=(',', ':')).encode()).hexdigest()
        with self.transaction() as c:
            old = c.execute('SELECT * FROM usage_reconciliation WHERE request_id=?', (data['request_id'],)).fetchone()
            if old:
                if old['fingerprint'] != fingerprint:raise UsageError('RECONCILIATION_CHANGED')
                return json.loads(old['result'])
            row = c.execute('SELECT * FROM usage_calls WHERE scope=? AND owner=? AND id=?', (scope, data['owner'], data['id'])).fetchone()
            if not row:raise UsageError('RESERVATION_NOT_FOUND')
            previous = self.accounting_record(row)
            if previous['revision'] != data['revision'] or row['status'] not in ('unknown', 'unknown_released') or (action == 'release_hold' and row['status'] != 'unknown'):
                raise UsageError('RECONCILIATION_CHANGED')
            if action == 'record_usage':
                if c.execute('SELECT 1 FROM usage_reconciliation WHERE scope=? AND evidence_ref=?', (scope, data['evidence_ref'].strip())).fetchone():raise UsageError('DUPLICATE_RECEIPT')
                p = json.loads(row['policy'])
                charged = (actual['input_tokens'] - actual['cached_input_tokens']) * p['input_weight'] + actual['cached_input_tokens'] * p['cached_input_weight'] + actual['output_tokens'] * p['output_weight']
                status = 'settled' if charged <= row['reserved'] else 'overrun'
                c.execute('UPDATE usage_calls SET status=?,charged=?,usage=?,updated=? WHERE scope=? AND owner=? AND id=?', (status, charged, json.dumps(actual), self.clock(), scope, data['owner'], data['id']))
            else:
                # Preserve original reservation, charge and absent receipt as evidence.
                c.execute('UPDATE usage_calls SET status=?,updated=? WHERE scope=? AND owner=? AND id=?', ('unknown_released', self.clock(), scope, data['owner'], data['id']))
            result = self.accounting_record(c.execute('SELECT * FROM usage_calls WHERE scope=? AND owner=? AND id=?', (scope, data['owner'], data['id'])).fetchone())
            c.execute('INSERT INTO usage_reconciliation VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)', (data['request_id'], scope, data['owner'], data['id'], administrator, action, fingerprint, data['reason'].strip(), data['evidence_ref'].strip() if actual is not None else None, data.get('evidence_sha256'), json.dumps(previous), json.dumps(result), self.clock()))
            return result
