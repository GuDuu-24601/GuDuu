# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""v1 gateway observations, not supplier signatures. No implicit installation.

Only server-owned dispatch identities and bounded numeric metadata are persisted.
The existing host/gateway secret is domain-separated; no new online key is made.
"""
from contextlib import contextmanager
import base64
import hashlib
import hmac
import json
from pathlib import Path
import re
import sqlite3
import time
import uuid
from platform_endpoint import approved_endpoint

AUDIENCE = 'guduu-personal-platform'
DOMAIN = 'guduu-personal-receipt-v1'

class EvidenceError(ValueError):
    pass

def canonical(value):
    return json.dumps(value,sort_keys=True,separators=(',', ':'),allow_nan=False).encode()

def digest(value):return hashlib.sha256(canonical(value)).hexdigest()

def signature(key, purpose, value):
    if type(key) is not bytes or len(key)!=32:raise EvidenceError('INVALID_KEY')
    derived=hmac.new(key,(DOMAIN+':'+purpose).encode(),hashlib.sha256).digest()
    return hmac.new(derived,canonical(value),hashlib.sha256).hexdigest()

def hexadecimal(value, length):
    if type(value) is not str or not re.fullmatch('[a-f0-9]{'+str(length)+'}',value):raise EvidenceError('INVALID_ID')

def binding(value):
    if type(value) is not dict or set(value)!={'actor','attempt','model','model_id','catalog_revision','rate_revision'}:raise EvidenceError('INVALID_BINDING')
    hexadecimal(value['actor'],64);hexadecimal(value['attempt'],32);hexadecimal(value['rate_revision'],64)
    for field in ('model','model_id','catalog_revision'):
        if type(value[field]) is not str or not re.fullmatch('[A-Za-z0-9._:/@+-]{1,200}',value[field]):raise EvidenceError('INVALID_BINDING')
    return value

def token(key, purpose, claims):
    raw=base64.urlsafe_b64encode(canonical(claims)).decode().rstrip('=')
    return 'r1.'+raw+'.'+signature(key,purpose,claims)

def verify_token(key,purpose,value,now=None):
    try:
        if type(value) is not str or len(value)>4096:raise ValueError()
        prefix,raw,sig=value.split('.')
        if prefix!='r1':raise ValueError()
        doc=json.loads(base64.urlsafe_b64decode(raw+'='*(-len(raw)%4)))
        if type(doc) is not dict or doc.get('audience')!=AUDIENCE or type(doc.get('issued')) is not int or not -5<=(time.time() if now is None else now)-doc['issued']<=60:raise ValueError()
        if not hmac.compare_digest(signature(key,purpose,doc),sig):raise ValueError()
        return doc
    except (ValueError,TypeError,KeyError):raise EvidenceError('FORBIDDEN') from None

def numeric(value,depth=0):
    if type(value) is not dict or depth>2:return {}
    if len(value)>32:raise EvidenceError('INVALID_USAGE')
    return {k:(v if type(v) is int else numeric(v,depth+1)) for k,v in value.items()
            if type(k) is str and re.fullmatch('[A-Za-z_]{1,64}',k) and
            (type(v) is int and 0<=v<=10**9 or type(v) is dict)}

def provider_id(value):
    return value if type(value) is str and re.fullmatch('[A-Za-z0-9._:/@+-]{1,200}',value) else None

def capture(raw, headers, *, endpoint=None, adapter=None):
    """Called at the authenticated upstream transport before normalization."""
    ids={k:provider_id(headers.get(k)) for k in ('request-id','x-request-id','x-goog-request-id')}
    return {'http_status':200,'endpoint_sha256':hashlib.sha256(endpoint.encode()).hexdigest() if endpoint else None,'adapter':adapter,
            'response_id':provider_id(raw.get('id',raw.get('responseId'))),
            'request_ids':ids,'missing_id_reason':None if any(ids.values()) or provider_id(raw.get('id',raw.get('responseId'))) else 'not_returned_or_invalid',
            'native_usage':numeric(raw.get('usage',raw.get('usageMetadata',{})))}

class ReceiptStore:
    def __init__(self,path,key,clock=time.time):self.path,self.key,self.clock=Path(path),key,clock
    def install(self):
        """Explicit operator-only migration; never called by startup or requests."""
        if self.path.is_symlink():raise EvidenceError('UNAVAILABLE')
        c=sqlite3.connect(self.path)
        try:
            c.executescript('''CREATE TABLE IF NOT EXISTS receipt_attempts(
                actor TEXT NOT NULL,attempt TEXT NOT NULL,binding TEXT NOT NULL,created INTEGER NOT NULL,
                PRIMARY KEY(actor,attempt));
                CREATE TABLE IF NOT EXISTS receipt_observations(
                actor TEXT NOT NULL,attempt TEXT NOT NULL,event TEXT UNIQUE NOT NULL,body TEXT NOT NULL,
                PRIMARY KEY(actor,attempt));
                CREATE TRIGGER IF NOT EXISTS receipt_attempt_no_update BEFORE UPDATE ON receipt_attempts BEGIN SELECT RAISE(ABORT,'APPEND_ONLY'); END;
                CREATE TRIGGER IF NOT EXISTS receipt_attempt_no_delete BEFORE DELETE ON receipt_attempts BEGIN SELECT RAISE(ABORT,'APPEND_ONLY'); END;
                CREATE TRIGGER IF NOT EXISTS receipt_observation_no_update BEFORE UPDATE ON receipt_observations BEGIN SELECT RAISE(ABORT,'APPEND_ONLY'); END;
                CREATE TRIGGER IF NOT EXISTS receipt_observation_no_delete BEFORE DELETE ON receipt_observations BEGIN SELECT RAISE(ABORT,'APPEND_ONLY'); END;''')
            c.commit()
        finally:c.close()
        self.path.chmod(0o600)
    @contextmanager
    def connection(self,write=False):
        if not self.path.is_file() or self.path.is_symlink() or self.path.stat().st_mode&0o077:raise EvidenceError('NOT_INITIALIZED')
        c=sqlite3.connect(self.path.resolve().as_uri()+('?mode=rw' if write else '?mode=ro'),uri=True,timeout=5)
        try:
            if not write:c.execute('PRAGMA query_only=ON')
            c.execute('BEGIN IMMEDIATE' if write else 'BEGIN')
            yield c
            c.commit()
        except BaseException:
            c.rollback();raise
        finally:c.close()
    def begin(self,bound):
        binding(bound)
        with self.connection(True) as c:
            try:c.execute('INSERT INTO receipt_attempts VALUES(?,?,?,?)',(bound['actor'],bound['attempt'],canonical(bound).decode(),int(self.clock())))
            except sqlite3.IntegrityError:raise EvidenceError('ATTEMPT_ALREADY_DISPATCHED') from None
    def save(self,bound,observation,usage):
        binding(bound)
        # Only internally captured, bounded fields; never store an entire response.
        if type(observation) is not dict or set(observation)!={'http_status','endpoint_sha256','adapter','response_id','request_ids','missing_id_reason','native_usage'}:raise EvidenceError('INVALID_OBSERVATION')
        doc={'version':1,'attestation':'gateway_observed_tls_response','audience':AUDIENCE,
             'binding':bound,'event':uuid.uuid4().hex,'observed':int(self.clock()),
             'provider':observation,'usage':numeric(usage),'normalizer':'personal-usage-v1'}
        if len(canonical(doc))>12000:raise EvidenceError('INVALID_OBSERVATION')
        with self.connection(True) as c:
            row=c.execute('SELECT binding FROM receipt_attempts WHERE actor=? AND attempt=?',(bound['actor'],bound['attempt'])).fetchone()
            if not row or row[0]!=canonical(bound).decode():raise EvidenceError('BINDING_MISMATCH')
            prior=c.execute('SELECT body FROM receipt_observations WHERE actor=? AND attempt=?',(bound['actor'],bound['attempt'])).fetchone()
            if prior:
                old=json.loads(prior[0])
                if old['provider']!=doc['provider'] or old['usage']!=doc['usage']:raise EvidenceError('RECEIPT_CONFLICT')
                return old
            c.execute('INSERT INTO receipt_observations VALUES(?,?,?,?)',(bound['actor'],bound['attempt'],doc['event'],canonical(doc).decode()))
        return doc
    def read(self,actor,attempt):
        hexadecimal(actor,64);hexadecimal(attempt,32)
        with self.connection() as c:
            row=c.execute('SELECT body FROM receipt_observations WHERE actor=? AND attempt=?',(actor,attempt)).fetchone()
            if row is None:raise EvidenceError('RECEIPT_UNAVAILABLE')
            doc=json.loads(row[0])
            return {'receipt':doc,'signature':signature(self.key,'observation',doc)}

def verify_receipt(key,envelope,actor,attempt):
    try:
        if type(envelope) is not dict or set(envelope)!={'receipt','signature'}:raise ValueError()
        doc=envelope['receipt'];bound=binding(doc['binding'])
        if doc['version']!=1 or doc['audience']!=AUDIENCE or doc['attestation']!='gateway_observed_tls_response' or (bound['actor'],bound['attempt'])!=(actor,attempt):raise ValueError()
        if not hmac.compare_digest(signature(key,'observation',doc),envelope['signature']):raise ValueError()
        hexadecimal(doc['event'],32)
        return doc
    except (ValueError,TypeError,KeyError):raise EvidenceError('UNTRUSTED_RECEIPT') from None

NOT_DISPATCHED = 'gateway_not_dispatched'
NOT_DISPATCHED_FIELDS = frozenset({'version','audience','attestation','actor','id','credential_sha256','http_status','issued'})

def credential_identity(key, value):
    """(actor, id) of a signed dispatch credential, legacy or r1; freshness is not checked.

    Lets the gateway attest a rejection of a stale but genuine credential. It never
    authorizes a model call: identity checks, including freshness, stay separate.
    """
    try:
        if type(key) is not bytes or len(key)!=32 or type(value) is not str or len(value)>4096:raise ValueError()
        parts=value.split('.')
        if len(parts)==3 and parts[0]=='r1':
            doc=json.loads(base64.urlsafe_b64decode(parts[1]+'='*(-len(parts[1])%4)))
            if type(doc) is not dict or not hmac.compare_digest(signature(key,'dispatch',doc),parts[2]):raise ValueError()
        elif len(parts)==2:
            if not hmac.compare_digest(hmac.new(key,parts[0].encode(),hashlib.sha256).hexdigest(),parts[1]):raise ValueError()
            doc=json.loads(base64.urlsafe_b64decode(parts[0]+'='*(-len(parts[0])%4)))
            if type(doc) is not dict:raise ValueError()
        else:raise ValueError()
        hexadecimal(doc['actor'],64);hexadecimal(doc['id'],32)
        return doc['actor'],doc['id']
    except (ValueError,TypeError,KeyError,UnicodeError):raise EvidenceError('FORBIDDEN') from None

def not_dispatched(key, credential, status, now=None):
    """Gateway-only: this exact request was rejected before any provider request."""
    actor,identity=credential_identity(key,credential)
    if type(status) is not int or not 400<=status<=599:raise EvidenceError('INVALID_STATUS')
    doc={'version':1,'audience':AUDIENCE,'attestation':NOT_DISPATCHED,'actor':actor,'id':identity,
         'credential_sha256':hashlib.sha256(credential.encode()).hexdigest(),'http_status':status,
         'issued':int(time.time() if now is None else now)}
    return {'attestation':doc,'signature':signature(key,'not_dispatched',doc)}

def verify_not_dispatched(key, envelope, credential, status, now=None):
    """Node-side: True only for a valid attestation bound to the credential it sent."""
    try:
        actor,identity=credential_identity(key,credential)
        if type(envelope) is not dict or set(envelope)!={'attestation','signature'} or type(envelope['signature']) is not str:raise ValueError()
        doc=envelope['attestation']
        if type(doc) is not dict or set(doc)!=NOT_DISPATCHED_FIELDS or type(doc['issued']) is not int or type(doc['http_status']) is not int:raise ValueError()
        expected={'version':1,'audience':AUDIENCE,'attestation':NOT_DISPATCHED,'actor':actor,'id':identity,
                  'credential_sha256':hashlib.sha256(credential.encode()).hexdigest(),'http_status':status}
        if any(doc[k]!=v or type(doc[k]) is not type(v) for k,v in expected.items()) or not 400<=status<=599:raise ValueError()
        if abs((time.time() if now is None else now)-doc['issued'])>600:raise ValueError()
        if not hmac.compare_digest(signature(key,'not_dispatched',doc),envelope['signature']):raise ValueError()
        return True
    except (ValueError,TypeError,KeyError,EvidenceError):raise EvidenceError('UNTRUSTED_NOT_DISPATCHED') from None

def not_dispatched_verifier(config_path, actor):
    """Release a metered hold only on the gateway's authenticated not-dispatched answer."""
    path=Path(config_path)
    def verify(authorization, status, body):
        if type(authorization) is not str or not authorization.startswith('Bearer ') or type(body) is not dict or 'not_dispatched' not in body:return False
        if path.is_symlink():return False
        key=bytes.fromhex(json.loads(path.read_text())['secret'])
        credential=authorization[7:]
        verify_not_dispatched(key,body['not_dispatched'],credential,status)
        return credential_identity(key,credential)[0]==actor
    return verify

def make_dispatch_authorization(config_path,actor,logical_id,selection,access=None):
    """The final route constructs a fresh meter; signing happens after reservation."""
    path=Path(config_path)
    cfg=json.loads(path.read_text())
    if cfg.get('receipt_evidence') is not True:return None
    if path.is_symlink() or path.stat().st_mode&0o077 or not approved_endpoint(cfg.get('endpoint')):raise EvidenceError('INVALID_CONFIG')
    hexadecimal(actor,64);hexadecimal(logical_id,32)
    frozen=dict(selection);expected=digest(cfg)
    def authorize(meter):
        current=json.loads(path.read_text())
        if digest(current)!=expected or path.is_symlink() or path.stat().st_mode&0o077:raise EvidenceError('CONFIG_CHANGED')
        if meter.owner!=actor or meter.scope!='personal' or not hasattr(meter.journal,'receipt_binding'):raise EvidenceError('UNSUPPORTED_LEDGER')
        bound=meter.journal.receipt_binding(meter.scope,actor,meter.identity)
        if bound['model']!=frozen['actual_model']:raise EvidenceError('MODEL_CHANGED')
        bound.update(model_id=frozen['model_id'],catalog_revision=frozen['revision'])
        binding(bound)
        claims={'audience':AUDIENCE,'actor':actor,'id':meter.identity,'issued':int(time.time()),
                'logical_id':logical_id,'metering':'weekly-v1','receipt':bound}
        if access is not None:claims['model_access']=access
        return token(bytes.fromhex(current['secret']),'dispatch',claims)
    return authorize
