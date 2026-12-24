# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Owner-authenticated, node-bound device approval keys. Never an egress tunnel."""
import base64
import hashlib
import json
from guduu_personal.privacy import privacy_mode
import os
import re
import secrets
import time
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from cryptography.exceptions import InvalidSignature

SCHEMA='guduu-privacy-pair-v1'

def required():
    value=privacy_mode.setting('GUDUU_REQUIRE_PRIVACY_DEVICE')
    if value not in ('0','1'):raise RuntimeError('PRIVACY_PAIRING_CONFIGURATION_INVALID')
    if value=='1' and privacy_mode.setting('GUDUU_REQUIRE_LOCAL_PRIVACY')!='1':raise RuntimeError('PRIVACY_PAIRING_CONFIGURATION_INVALID')
    return value=='1'

def binding(host,actor):return hashlib.sha256((host.SERVER+'\0'+actor).encode()).hexdigest()
def unpack(value,size):
    if type(value) is not str:raise ValueError()
    raw=base64.b64decode(value,validate=True)
    if len(raw)!=size:raise ValueError()
    return raw

def records(host,c,actor):
    if not c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='privacy_devices'").fetchone():return []
    return [host.unseal(actor,'privacy-device:'+r['device'],r['document']) for r in c.execute('SELECT device,document FROM privacy_devices WHERE actor=?',(actor,))]

def save(host,c,actor,doc):
    c.execute('CREATE TABLE IF NOT EXISTS privacy_devices(actor TEXT,device TEXT,document TEXT,PRIMARY KEY(actor,device))')
    c.execute('INSERT OR REPLACE INTO privacy_devices VALUES(?,?,?)',(actor,doc['device'],host.seal(actor,'privacy-device:'+doc['device'],doc)))
    c.execute('CREATE TABLE IF NOT EXISTS privacy_device_events(actor TEXT,id TEXT,document TEXT,PRIMARY KEY(actor,id))')
    identifier=secrets.token_hex(16)
    event={k:doc[k] for k in ('device','generation','state','fingerprint','binding')};event['time']=time.time()
    if doc.get('registration'):event['registration']=doc['registration']
    c.execute('INSERT INTO privacy_device_events VALUES(?,?,?)',(actor,identifier,host.seal(actor,'privacy-device-event:'+identifier,event)))

def project(host,c,actor):
    active=[d for d in records(host,c,actor) if d['binding']==binding(host,actor)] if required() else []
    return {'schema':SCHEMA,'required':required(),'automatic_registration':'first-device-record-v1','binding':binding(host,actor),'devices':[
        {k:d[k] for k in ('device','generation','state','fingerprint')}|({'state':'expired'} if d['state']=='pending' and time.time()>=d['expires_at'] else {}) for d in active],
        'gateway_location':'node_loopback','remote_mac_tunnel':False}

def message(host,actor,doc,body):
    values=[SCHEMA,'approve',binding(host,actor),doc['device'],doc['generation'],body['thread'],body['id'],body['revision'],body['review_id'],body['digest']]
    return json.dumps(values,ensure_ascii=True,separators=(',',':')).encode()

def review(host,c,actor,account,turn,card):
    if not card or not required():return card
    body={'thread':account['thread'],'id':turn,'revision':account['revision'],'review_id':card['id'],'digest':card['digest']}
    challenges=[]
    for doc in records(host,c,actor):
        if doc['state']=='paired' and doc['binding']==binding(host,actor):
            challenges.append({k:doc[k] for k in ('device','generation','fingerprint')}|{'message':base64.b64encode(message(host,actor,doc,body)).decode()})
    return {**card,'device_required':True,'device_challenges':challenges}

def verify_review(host,c,actor,body, *, conversation_send=False, selected_files=None):
    proof=body.get('device_proof')
    if type(proof) is not dict or set(proof)!={'device','generation','signature'}:raise host.Rejected('PRIVACY_DEVICE_REQUIRED',409)
    doc=next((d for d in records(host,c,actor) if d['device']==proof['device']),None)
    if not doc or doc['state']!='paired' or doc['binding']!=binding(host,actor) or doc['generation']!=proof['generation']:raise host.Rejected('PRIVACY_DEVICE_REVOKED',409)
    if conversation_send:
        values=[SCHEMA,'send-current-conversation',binding(host,actor),doc['device'],doc['generation'],
                body['thread'],body['id'],body['revision'],hashlib.sha256(body['text'].encode()).hexdigest()]
        if selected_files is not None:
            values[1]='send-private-context'
            values.extend(f['id']+'.'+f['digest'] for f in sorted(selected_files,key=lambda f:f['id']))
        signed=json.dumps(values,ensure_ascii=True,separators=(',',':')).encode()
    else:signed=message(host,actor,doc,body)
    try:Ed25519PublicKey.from_public_bytes(unpack(doc['public_key'],32)).verify(unpack(proof['signature'],64),signed)
    except (ValueError,TypeError,InvalidSignature):raise host.Rejected('PRIVACY_DEVICE_SIGNATURE_INVALID',409) from None
    return {'device':doc['device'],'generation':doc['generation'],'binding':doc['binding']}

def verify_action(host,c,actor,action,fields,proof):
    """The approval of one paired device that signed exactly this action and these fields."""
    if type(proof) is not dict or set(proof)!={'device','generation','signature'}:raise host.Rejected('PRIVACY_DEVICE_REQUIRED',409)
    doc=next((d for d in records(host,c,actor) if d['device']==proof['device']),None)
    if not doc or doc['state']!='paired' or doc['binding']!=binding(host,actor) or doc['generation']!=proof['generation']:raise host.Rejected('PRIVACY_DEVICE_REVOKED',409)
    signed=json.dumps([SCHEMA,action,doc['binding'],doc['device'],doc['generation'],*fields],ensure_ascii=True,separators=(',',':')).encode()
    try:Ed25519PublicKey.from_public_bytes(unpack(doc['public_key'],32)).verify(unpack(proof['signature'],64),signed)
    except (ValueError,TypeError,InvalidSignature):raise host.Rejected('PRIVACY_DEVICE_SIGNATURE_INVALID',409) from None
    return {'device':doc['device'],'generation':doc['generation'],'binding':doc['binding']}

def check_current(host,c,actor,approval):
    if not required():return
    if not approval:raise RuntimeError('PRIVACY_DEVICE_REQUIRED')
    doc=next((d for d in records(host,c,actor) if d['device']==approval['device']),None)
    if not doc or doc['state']!='paired' or any(doc[k]!=approval[k] for k in ('generation','binding')) or doc['binding']!=binding(host,actor):raise RuntimeError('PRIVACY_DEVICE_REVOKED')

def handle(host,actor,body):
    action=body.get('action');fields={'action','revision','device'}
    automatic = action in ('privacy_enroll_begin', 'privacy_enroll_activate')
    if automatic:
        action = action.replace('privacy_enroll_', 'privacy_pair_')
    extra={'privacy_pair_begin':{'public_key','reviewed'},'privacy_pair_activate':{'generation','signature','reviewed'},'privacy_pair_revoke':{'generation','reviewed'}}
    if not required() or action not in extra or set(body)!=fields|(extra[action]-{'reviewed'} if automatic else extra[action]) or (not automatic and body.get('reviewed') is not True) or type(body.get('device')) is not str or not re.fullmatch('[A-Za-z0-9_-]{1,128}',body['device']):raise host.Rejected('INVALID_REQUEST')
    with host.database() as c:
        account=host.account(c,actor)
        if body['revision']!=account['revision']:raise host.Rejected('CHANGED',409)
        rows=records(host,c,actor);doc=next((d for d in rows if d['device']==body['device']),None)
        if action=='privacy_pair_begin':
            # Authenticated first registration only. Revoked, pending, expired or
            # mismatched records require explicit recovery, never silent replacement.
            if automatic and doc is not None:raise host.Rejected('PRIVACY_DEVICE_RECOVERY_REQUIRED',409)
            try:raw=unpack(body['public_key'],32)
            except (ValueError,TypeError):raise host.Rejected('INVALID_REQUEST') from None
            if doc is None and len(rows)>=24:raise host.Rejected('PRIVACY_DEVICE_LIMIT',409)
            # A currently paired device keeps its key until the owner revokes it.
            # Pending pairings may be restarted; a pairing bound to an old account
            # binding cannot be revoked or used, so it may be replaced.
            if doc and doc['state']=='paired' and doc['binding']==binding(host,actor):raise host.Rejected('PRIVACY_DEVICE_ALREADY_PAIRED',409)
            doc={'device':body['device'],'generation':secrets.token_hex(16),'state':'pending','binding':binding(host,actor),'public_key':body['public_key'],'fingerprint':hashlib.sha256(raw).hexdigest(),'expires_at':time.time()+300}
            if automatic:doc['registration']='authenticated-first-device-v1'
            doc['challenge']=base64.b64encode(json.dumps([SCHEMA,'pair',doc['binding'],doc['device'],doc['generation'],doc['fingerprint'],secrets.token_hex(32)],separators=(',',':')).encode()).decode()
            save(host,c,actor,doc)
            return {'privacy_pairing':project(host,c,actor),'challenge':{k:doc[k] for k in ('device','generation','binding','fingerprint','challenge','expires_at')}}
        if not doc or doc['binding']!=binding(host,actor) or doc['generation']!=body['generation']:raise host.Rejected('PRIVACY_DEVICE_CHANGED',409)
        if automatic and doc.get('registration')!='authenticated-first-device-v1':raise host.Rejected('PRIVACY_DEVICE_RECOVERY_REQUIRED',409)
        if action=='privacy_pair_revoke':
            if doc['state']!='revoked':
                doc['state']='revoked';doc.pop('challenge',None);save(host,c,actor,doc)
        else:
            if doc['state']!='pending' or time.time()>=doc['expires_at']:raise host.Rejected('PRIVACY_PAIRING_EXPIRED',409)
            try:Ed25519PublicKey.from_public_bytes(unpack(doc['public_key'],32)).verify(unpack(body['signature'],64),base64.b64decode(doc['challenge']))
            except (ValueError,TypeError,InvalidSignature):raise host.Rejected('PRIVACY_DEVICE_SIGNATURE_INVALID',409) from None
            doc['state']='paired';doc.pop('challenge',None);save(host,c,actor,doc)
        return {'privacy_pairing':project(host,c,actor)}
