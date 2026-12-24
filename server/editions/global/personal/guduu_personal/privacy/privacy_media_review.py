# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Owner-bound local image preview/confirmation. Never an external send permit."""
import base64
import hashlib
import json
import os
from pathlib import Path
import secrets
import subprocess
import sys
import tempfile
import time


def render(image,regions):
    if type(image) is not str or len(image)>5_400_000:raise ValueError('INVALID_MEDIA')
    if type(regions) is not list or not 1<=len(regions)<=64:raise ValueError('INVALID_REGION')
    raw=base64.b64decode(image,validate=True)
    if not 0<len(raw)<=4_000_000:raise ValueError('INVALID_MEDIA')
    with tempfile.TemporaryDirectory(prefix='guduu-private-preview-') as tmp:
        directory=Path(tmp);(directory/'request.json').write_text(json.dumps({'image':image,'regions':regions}))
        env={'PATH':os.defpath,'HOME':tmp,'TMPDIR':tmp,'PYTHONDONTWRITEBYTECODE':'1'}
        with (directory/'worker-output').open('w+b') as log:
            subprocess.run([sys.executable,str((Path(__file__).resolve().parents[2] / 'privacy_image_worker.py')),tmp],env=env,cwd=tmp,stdout=log,stderr=subprocess.DEVNULL,timeout=12,check=True,close_fds=True)
            log.seek(0);output=log.read(4097)
        if len(output)>4096:raise ValueError('INVALID_MEDIA')
        info=json.loads(output);data=(directory/'result.png').read_bytes()
        if not data.startswith(b'\x89PNG\r\n\x1a\n') or len(data)>4_000_000:raise ValueError('INVALID_MEDIA')
        return {'image':base64.b64encode(data).decode(),'mime':'image/png','width':info['width'],'height':info['height'],'digest':hashlib.sha256(data).hexdigest(),'source_digest':hashlib.sha256(raw).hexdigest()}


def view(doc):
    return {k:doc[k] for k in ('id','thread','revision','image','mime','width','height','digest','source_digest','expires_at','state','regions')}|{'cloud_sent':False,'external_send_permit':False,'method':'explicit_opaque_regions','automatic_detection':False}


def handle(host,actor,body):
    action=body.get('action');base={'action','revision','thread'}
    fields={'privacy_media_prepare':{'image','regions'},'privacy_media_confirm':{'id','digest','reviewed'},'privacy_media_status':set()}
    if action not in fields or set(body)!=base|fields[action]:raise host.Rejected('INVALID_REQUEST')
    def owned(c):
        account=host.account(c,actor)
        if body['revision']!=account['revision'] or body['thread']!=account['thread']:raise host.Rejected('CHANGED',409)
    with host.database() as c:owned(c)
    if action=='privacy_media_prepare':
        try:output=render(body['image'],body['regions'])
        except (ValueError,TypeError,KeyError,OSError,subprocess.SubprocessError):raise host.Rejected('MEDIA_ISOLATED_CONVERSION_FAILED',409) from None
        doc={**output,'id':secrets.token_hex(16),'thread':body['thread'],'revision':body['revision'],'expires_at':time.time()+600,'state':'pending','regions':body['regions']}
        with host.database() as c:
            owned(c)
            c.execute('CREATE TABLE IF NOT EXISTS privacy_media_reviews(actor TEXT PRIMARY KEY,document TEXT)')
            c.execute('INSERT OR REPLACE INTO privacy_media_reviews VALUES(?,?)',(actor,host.seal(actor,'privacy-media-review',doc)))
        return {'privacy_media':view(doc)}
    with host.database() as c:
        owned(c)
        if not c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='privacy_media_reviews'").fetchone():raise host.Rejected('MEDIA_REVIEW_MISSING',409)
        row=c.execute('SELECT document FROM privacy_media_reviews WHERE actor=?',(actor,)).fetchone()
        if not row:raise host.Rejected('MEDIA_REVIEW_MISSING',409)
        doc=host.unseal(actor,'privacy-media-review',row['document'])
        if not doc.get('regions') or doc['thread']!=body['thread'] or doc['revision']!=body['revision'] or time.time()>=doc['expires_at']:raise host.Rejected('MEDIA_REVIEW_EXPIRED',409)
        if action=='privacy_media_confirm':
            if body.get('reviewed') is not True or body.get('id')!=doc['id'] or body.get('digest')!=doc['digest']:raise host.Rejected('MEDIA_REVIEW_CHANGED',409)
            if hashlib.sha256(base64.b64decode(doc['image'],validate=True)).hexdigest()!=doc['digest']:raise host.Rejected('MEDIA_REVIEW_CHANGED',409)
            if doc['state']!='approved':
                doc['state']='approved';c.execute('UPDATE privacy_media_reviews SET document=? WHERE actor=?',(host.seal(actor,'privacy-media-review',doc),actor))
        return {'privacy_media':view(doc)}


def approved(host,c,actor):
    account=host.account(c,actor)
    if not c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='privacy_media_reviews'").fetchone():raise RuntimeError('LOCAL_PRIVACY_MEDIA_UNAPPROVED')
    row=c.execute('SELECT document FROM privacy_media_reviews WHERE actor=?',(actor,)).fetchone()
    if not row:raise RuntimeError('LOCAL_PRIVACY_MEDIA_UNAPPROVED')
    doc=host.unseal(actor,'privacy-media-review',row['document'])
    if not doc.get('regions') or doc['state']!='approved' or doc['thread']!=account['thread'] or doc['revision']!=account['revision'] or time.time()>=doc['expires_at']:raise RuntimeError('LOCAL_PRIVACY_MEDIA_UNAPPROVED')
    if hashlib.sha256(base64.b64decode(doc['image'],validate=True)).hexdigest()!=doc['digest']:raise RuntimeError('LOCAL_PRIVACY_MEDIA_UNAPPROVED')
    return doc


def attach(host,actor,body):
    from guduu_personal.files import attachments
    if set(body)!={'action','revision','thread','id','digest'}:raise host.Rejected('INVALID_REQUEST')
    with host.database() as c:
        try:doc=approved(host,c,actor)
        except RuntimeError:raise host.Rejected('MEDIA_REVIEW_CHANGED',409) from None
        if any(body[k]!=doc[k] for k in ('revision','thread','id','digest')):raise host.Rejected('MEDIA_REVIEW_CHANGED',409)
        attachments.install(c)
        old=c.execute('SELECT turn_id FROM attachments WHERE actor=? AND id=?',(actor,doc['id'])).fetchone()
        if old:
            if old['turn_id']:raise host.Rejected('ATTACHMENT_CHANGED',409)
            return host.snapshot(c,actor)
        if len(attachments.drafts(host,c,actor,doc['thread']))>=attachments.MAX_ATTACHMENTS or c.execute('SELECT count(*) FROM attachments WHERE actor=?',(actor,)).fetchone()[0]>=200:raise host.Rejected('ATTACHMENT_LIMIT')
        raw=base64.b64decode(doc['image'],validate=True)
        file={'privacy_reviewed':True,'id':doc['id'],'name':'Reviewed-image.png','kind':'image','image':'data:image/png;base64,'+doc['image'],'original':doc['image'],'size':len(raw),'digest':doc['digest'],'width':doc['width'],'height':doc['height'],'resized':False}
        c.execute('INSERT INTO attachments VALUES(?,?,?,?,?,?)',(actor,doc['id'],doc['thread'],'',time.time(),host.seal(actor,'attachment:'+doc['id'],file)))
        return host.snapshot(c,actor)
