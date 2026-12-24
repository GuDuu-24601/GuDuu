# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Encrypted owner-bound media previews. Approval is NOT a model send permit."""
import base64
import hashlib
import secrets
import time
from guduu_personal.files import media_broker_client


def view(doc):
    keys=('id','thread','revision','data','format','mime','digest','source_digest','duration','method','edits','expires_at','state')
    return {k:doc[k] for k in keys}|{'automatic_detection':False,'external_send_permit':False,'cloud_sent':False}


def handle(host,actor,body):
    action=body.get('action');fields={'privacy_av_prepare':{'format','data','edits'},'privacy_av_status':set(),'privacy_av_confirm':{'id','digest','reviewed'}}
    if action not in fields or set(body)!={'action','thread','revision'}|fields[action]:raise host.Rejected('INVALID_REQUEST')
    def owned(c):
        account=host.account(c,actor)
        if account['revision']!=body['revision'] or account['thread']!=body['thread']:raise host.Rejected('CHANGED',409)
    with host.database() as c:owned(c)
    if action=='privacy_av_prepare':
        try:
            if type(body['data']) is not str or len(body['data'])>5_400_000 or body['format'] not in ('wav','mp4'):raise ValueError()
            raw=base64.b64decode(body['data'],validate=True)
            result=media_broker_client.convert(raw,body['format'],body['edits'])
        except (ValueError,KeyError,TypeError,RuntimeError,OSError):raise host.Rejected('MEDIA_ISOLATED_CONVERSION_FAILED',409) from None
        if host.identify()!=actor:raise host.Rejected('LOGIN_REQUIRED',401)
        doc={**result,'id':secrets.token_hex(16),'thread':body['thread'],'revision':body['revision'],'edits':body['edits'],'expires_at':time.time()+600,'state':'pending'}
        with host.database() as c:
            owned(c)
            c.execute('CREATE TABLE IF NOT EXISTS privacy_av_reviews(actor TEXT PRIMARY KEY,document TEXT)')
            c.execute('INSERT OR REPLACE INTO privacy_av_reviews VALUES(?,?)',(actor,host.seal(actor,'privacy-av-review',doc)))
        return {'privacy_av':view(doc)}
    with host.database() as c:
        owned(c)
        if not c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='privacy_av_reviews'").fetchone():raise host.Rejected('MEDIA_REVIEW_MISSING',409)
        row=c.execute('SELECT document FROM privacy_av_reviews WHERE actor=?',(actor,)).fetchone()
        if not row:raise host.Rejected('MEDIA_REVIEW_MISSING',409)
        doc=host.unseal(actor,'privacy-av-review',row['document'])
        if doc['thread']!=body['thread'] or doc['revision']!=body['revision'] or time.time()>=doc['expires_at']:raise host.Rejected('MEDIA_REVIEW_EXPIRED',409)
        if hashlib.sha256(base64.b64decode(doc['data'],validate=True)).hexdigest()!=doc['digest']:raise host.Rejected('MEDIA_REVIEW_CHANGED',409)
        if action=='privacy_av_confirm':
            if body['reviewed'] is not True or body['id']!=doc['id'] or body['digest']!=doc['digest']:raise host.Rejected('MEDIA_REVIEW_CHANGED',409)
            doc['state']='approved'
            c.execute('UPDATE privacy_av_reviews SET document=? WHERE actor=?',(host.seal(actor,'privacy-av-review',doc),actor))
        return {'privacy_av':view(doc)}


def approved(host,c,actor):
    account=host.account(c,actor)
    if not c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='privacy_av_reviews'").fetchone():raise RuntimeError('LOCAL_PRIVACY_MEDIA_UNAPPROVED')
    row=c.execute('SELECT document FROM privacy_av_reviews WHERE actor=?',(actor,)).fetchone()
    if not row:raise RuntimeError('LOCAL_PRIVACY_MEDIA_UNAPPROVED')
    doc=host.unseal(actor,'privacy-av-review',row['document'])
    if doc['state']!='approved' or doc['thread']!=account['thread'] or doc['revision']!=account['revision'] or time.time()>=doc['expires_at']:raise RuntimeError('LOCAL_PRIVACY_MEDIA_UNAPPROVED')
    if hashlib.sha256(base64.b64decode(doc['data'],validate=True)).hexdigest()!=doc['digest']:raise RuntimeError('LOCAL_PRIVACY_MEDIA_UNAPPROVED')
    return doc


def check_files(host,c,actor,files):
    media=[f for f in files if f.get('kind') in ('audio','video')]
    if not media:return
    doc=approved(host,c,actor)
    key='audio' if doc['format']=='wav' else 'video'
    for item in media:
        if item.get('id')!=doc['id'] or item.get('digest')!=doc['digest'] or item.get('kind')!=key or item.get(key)!='data:'+doc['mime']+';base64,'+doc['data']:raise RuntimeError('LOCAL_PRIVACY_MEDIA_UNAPPROVED')


def attach(host,actor,body):
    from guduu_personal.files import attachments; from guduu_personal.privacy import privacy_boundary
    if not privacy_boundary.required():raise host.Rejected('LOCAL_PRIVACY_GATEWAY_UNAVAILABLE',409)
    if set(body)!={'action','thread','revision','id','digest'}:raise host.Rejected('INVALID_REQUEST')
    with host.database() as c:
        try:doc=approved(host,c,actor)
        except RuntimeError:raise host.Rejected('MEDIA_REVIEW_CHANGED',409) from None
        if any(body[k]!=doc[k] for k in ('thread','revision','id','digest')):raise host.Rejected('MEDIA_REVIEW_CHANGED',409)
        attachments.install(c)
        old=c.execute('SELECT turn_id FROM attachments WHERE actor=? AND id=?',(actor,doc['id'])).fetchone()
        if old:
            if old['turn_id']:raise host.Rejected('ATTACHMENT_CHANGED',409)
            return host.snapshot(c,actor)
        if len(attachments.drafts(host,c,actor,doc['thread']))>=attachments.MAX_ATTACHMENTS or c.execute('SELECT count(*) FROM attachments WHERE actor=?',(actor,)).fetchone()[0]>=200:raise host.Rejected('ATTACHMENT_LIMIT')
        kind='audio' if doc['format']=='wav' else 'video'
        item={'privacy_av':True,'id':doc['id'],'name':'Reviewed-media.'+doc['format'],'kind':kind,kind:'data:'+doc['mime']+';base64,'+doc['data'],'original':doc['data'],'size':doc['size'],'digest':doc['digest'],'duration_seconds':doc['duration'],'has_audio':kind=='audio','mime_type':doc['mime']}
        c.execute('INSERT INTO attachments VALUES(?,?,?,?,?,?)',(actor,doc['id'],doc['thread'],'',time.time(),host.seal(actor,'attachment:'+doc['id'],item)))
        return host.snapshot(c,actor)
