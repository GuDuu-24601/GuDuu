# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Owner-bound Office conversion preview; confirmation stages reviewed PDF text."""
import base64,hashlib,secrets,time
from guduu_personal.files import attachments
from guduu_personal.office import office_broker_client


def view(doc):
    return {k:doc[k] for k in ('id','thread','revision','source_digest','source_format','digest','data','pages','text','expires_at','state')}|{'cloud_sent':False,'external_send_permit':False,'format':'pdf','automatic_redaction':False}

def handle(host,actor,body):
    action=body.get('action');base={'action','revision','thread'}
    fields=base|({'data','format'} if action=='privacy_office_prepare' else {'id','digest','reviewed'} if action=='privacy_office_confirm' else {'id','digest'} if action=='privacy_office_attach' else set())
    if action not in ('privacy_office_prepare','privacy_office_status','privacy_office_confirm','privacy_office_attach') or set(body)!=fields:raise host.Rejected('INVALID_REQUEST')
    def owned(c):
        a=host.account(c,actor)
        if a['thread']!=body['thread'] or a['revision']!=body['revision']:raise host.Rejected('CHANGED',409)
    with host.database() as c:owned(c)
    if action=='privacy_office_prepare':
        try:
            if body['format'] not in ('docx','xlsx','pptx') or type(body['data']) is not str or len(body['data'])>5_400_000:raise ValueError()
            raw=base64.b64decode(body['data'],validate=True)
            result=office_broker_client.convert(raw,body['format'])
        except (ValueError,RuntimeError,TypeError):raise host.Rejected('OFFICE_ISOLATED_CONVERSION_FAILED',409) from None
        if host.identify()!=actor:raise host.Rejected('LOGIN_REQUIRED',401)
        doc={**result,'source_format':body['format'],'id':secrets.token_hex(16),'thread':body['thread'],'revision':body['revision'],'expires_at':time.time()+600,'state':'pending'}
        with host.database() as c:
            owned(c);c.execute('CREATE TABLE IF NOT EXISTS privacy_office_reviews(actor TEXT PRIMARY KEY,document TEXT)')
            c.execute('INSERT OR REPLACE INTO privacy_office_reviews VALUES(?,?)',(actor,host.seal(actor,'privacy-office-review',doc)))
        return {'privacy_office':view(doc)}
    with host.database() as c:
        owned(c)
        row=c.execute('SELECT document FROM privacy_office_reviews WHERE actor=?',(actor,)).fetchone() if c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='privacy_office_reviews'").fetchone() else None
        if not row:raise host.Rejected('OFFICE_REVIEW_MISSING',409)
        doc=host.unseal(actor,'privacy-office-review',row['document'])
        if doc['thread']!=body['thread'] or doc['revision']!=body['revision'] or time.time()>=doc['expires_at']:raise host.Rejected('OFFICE_REVIEW_EXPIRED',409)
        if action!='privacy_office_status' and (body['id']!=doc['id'] or body['digest']!=doc['digest']):raise host.Rejected('OFFICE_REVIEW_CHANGED',409)
        if hashlib.sha256(base64.b64decode(doc['data'],validate=True)).hexdigest()!=doc['digest']:raise host.Rejected('OFFICE_REVIEW_CHANGED',409)
        if action=='privacy_office_confirm':
            if body['reviewed'] is not True:raise host.Rejected('OFFICE_REVIEW_CHANGED',409)
            doc['state']='approved';c.execute('UPDATE privacy_office_reviews SET document=? WHERE actor=?',(host.seal(actor,'privacy-office-review',doc),actor))
        if action=='privacy_office_attach':
            if doc['state']!='approved':raise host.Rejected('OFFICE_REVIEW_UNAPPROVED',409)
            attachments.install(c)
            old=c.execute('SELECT turn_id FROM attachments WHERE actor=? AND id=?',(actor,doc['id'])).fetchone()
            if old:
                if old['turn_id']:raise host.Rejected('ATTACHMENT_CHANGED',409)
                return host.snapshot(c,actor)
            if len(attachments.drafts(host,c,actor,doc['thread']))>=attachments.MAX_ATTACHMENTS or c.execute('SELECT count(*) FROM attachments WHERE actor=?',(actor,)).fetchone()[0]>=200:raise host.Rejected('ATTACHMENT_LIMIT')
            item={'privacy_reviewed':True,'id':doc['id'],'name':'Reviewed-office.pdf','kind':'text','text':doc['text'],'characters':len(doc['text']),'source_format':doc['source_format'],'size':len(base64.b64decode(doc['data'])),'digest':doc['digest'],'original':doc['data']}
            c.execute('INSERT INTO attachments VALUES(?,?,?,?,?,?)',(actor,doc['id'],doc['thread'],'',time.time(),host.seal(actor,'attachment:'+doc['id'],item)))
            return host.snapshot(c,actor)
        return {'privacy_office':view(doc)}
