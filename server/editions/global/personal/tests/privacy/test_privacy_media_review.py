# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
import base64
import contextlib
import hashlib
import io
import json
import sqlite3
import unittest
from types import SimpleNamespace
from unittest.mock import patch
from PIL import Image,PngImagePlugin
import privacy_image_worker as worker
from guduu_personal.privacy import privacy_media_review as review

class ReviewTests(unittest.TestCase):
    def setUp(self):
        out=io.BytesIO();meta=PngImagePlugin.PngInfo();meta.add_text('private','synthetic secret');Image.new('RGB',(16,12),'white').save(out,format='PNG',pnginfo=meta);self.raw=out.getvalue()
    def test_pixels_and_metadata_removed_without_resize(self):
        data,w,h=worker.mask(self.raw,[[2,3,8,9]])
        with Image.open(io.BytesIO(data)) as image:
            self.assertEqual((w,h),(16,12));self.assertEqual(image.info,{})
            self.assertEqual(image.getpixel((2,3)),(0,0,0));self.assertEqual(image.getpixel((7,8)),(0,0,0));self.assertEqual(image.getpixel((8,9)),(255,255,255))
        self.assertNotIn(b'synthetic secret',data)
    def test_transparent_hidden_pixels_are_not_revealed(self):
        out=io.BytesIO();Image.new('RGBA',(16,12),(255,0,0,0)).save(out,format='PNG')
        data,_,_=worker.mask(out.getvalue(),[[0,0,1,1]])
        with Image.open(io.BytesIO(data)) as image:self.assertEqual(image.getpixel((15,11)),(255,255,255))
    def test_invalid_masks_and_animated_images_rejected(self):
        for boxes in ([],[[0,0,17,12]],[[0,0,0,1]],[[True,0,1,1]],[[0.5,0,1,1]]):
            with self.assertRaises(ValueError):worker.mask(self.raw,boxes)
        out=io.BytesIO();Image.new('RGB',(16,12),'white').save(out,format='PNG',save_all=True,append_images=[Image.new('RGB',(16,12),'black')])
        with self.assertRaises(ValueError):worker.mask(out.getvalue(),[[0,0,1,1]])
    def test_owner_revision_digest_expiry_and_replacement(self):
        c=sqlite3.connect(':memory:');c.row_factory=sqlite3.Row;self.addCleanup(c.close)
        @contextlib.contextmanager
        def database():yield c
        class Rejected(Exception):pass
        account={'revision':'r','thread':'t'}
        host=SimpleNamespace(database=database,account=lambda *a:account,seal=lambda a,k,d:json.dumps(d),unseal=lambda a,k,d:json.loads(d),Rejected=Rejected)
        image,w,h=worker.mask(self.raw,[[0,0,4,4]])
        output={'image':base64.b64encode(image).decode(),'mime':'image/png','width':w,'height':h,'digest':hashlib.sha256(image).hexdigest(),'source_digest':hashlib.sha256(self.raw).hexdigest()}
        body={'revision':'r','thread':'t','action':'privacy_media_prepare','image':base64.b64encode(self.raw).decode(),'regions':[[0,0,4,4]]}
        with patch.object(review,'render',return_value=output):first=review.handle(host,'one',body)['privacy_media']
        confirm={'revision':'r','thread':'t','action':'privacy_media_confirm','id':first['id'],'digest':first['digest'],'reviewed':True}
        for changes in ({'digest':'bad'},{'reviewed':False},{'revision':'stale'},{'thread':'other'}):
            with self.assertRaises(Rejected):review.handle(host,'one',{**confirm,**changes})
        with self.assertRaises(Rejected):review.handle(host,'two',confirm)
        approved=review.handle(host,'one',confirm)['privacy_media'];self.assertEqual(approved['state'],'approved');self.assertFalse(approved['external_send_permit']);self.assertFalse(approved['cloud_sent'])
        self.assertEqual(review.handle(host,'one',confirm)['privacy_media'],approved)
        with patch.object(review.time,'time',return_value=first['expires_at']):
            with self.assertRaises(Rejected):review.handle(host,'one',confirm)
        saved=c.execute('SELECT document FROM privacy_media_reviews').fetchone()[0]
        def changed(*args):account['revision']='new';return output
        with patch.object(review,'render',side_effect=changed):
            with self.assertRaises(Rejected):review.handle(host,'one',body)
        self.assertEqual(c.execute('SELECT document FROM privacy_media_reviews').fetchone()[0],saved)
        account['revision']='r'
        with patch.object(review,'render',return_value=output):review.handle(host,'one',body)
        with self.assertRaises(Rejected):review.handle(host,'one',confirm)
    def test_authenticated_handler_reports_converter_failure(self):
        import test_sessions
        service=test_sessions.service;case=test_sessions.Sessions();case.setUp();self.addCleanup(case.doCleanups)
        state=case.state()
        body={'action':'privacy_media_prepare','revision':state['revision'],'thread':state['thread'],'image':'fixture','regions':[]}
        with patch.object(review,'render',side_effect=ValueError('invalid')):
            response=case.call(body);self.assertEqual(response.status_code,409);self.assertIn('MEDIA_ISOLATED_CONVERSION_FAILED',response.get_data(as_text=True))

    def test_authenticated_preview_confirm_uses_encrypted_record(self):
        import test_sessions
        service=test_sessions.service;case=test_sessions.Sessions();case.setUp();self.addCleanup(case.doCleanups)
        state=case.state();data,w,h=worker.mask(self.raw,[[0,0,4,4]])
        output={'image':base64.b64encode(data).decode(),'mime':'image/png','width':w,'height':h,'digest':hashlib.sha256(data).hexdigest(),'source_digest':hashlib.sha256(self.raw).hexdigest()}
        base={'revision':state['revision'],'thread':state['thread']}
        with patch.object(review,'render',return_value=output):
            response=case.call({**base,'action':'privacy_media_prepare','image':'fixture','regions':[[0,0,4,4]]})
        self.assertEqual(response.status_code,200,response.get_data(as_text=True));preview=response.get_json()['privacy_media']
        with service.database() as c:
            saved=c.execute('SELECT document FROM privacy_media_reviews WHERE actor=?',('one',)).fetchone()[0]
            self.assertNotIn(output['image'],saved)
        confirmed=case.call({**base,'action':'privacy_media_confirm','id':preview['id'],'digest':preview['digest'],'reviewed':True})
        self.assertEqual(confirmed.status_code,200);self.assertEqual(confirmed.get_json()['privacy_media']['state'],'approved')
        self.assertFalse(confirmed.get_json()['privacy_media']['cloud_sent'])
        attached=case.call({**base,'action':'privacy_media_attach','id':preview['id'],'digest':preview['digest']})
        self.assertEqual(attached.status_code,200,attached.get_data(as_text=True))
        item=next(x for x in attached.get_json()['attachments'] if x['id']==preview['id'])
        self.assertEqual(item['digest'],preview['digest'])
        repeated=case.call({**base,'action':'privacy_media_attach','id':preview['id'],'digest':preview['digest']})
        self.assertEqual(repeated.status_code,200);self.assertEqual(len(repeated.get_json()['attachments']),1)
        bad=case.call({**base,'action':'privacy_media_attach','id':preview['id'],'digest':'wrong'})
        self.assertEqual(bad.status_code,409)
        with service.database() as c:
            legacy=service.unseal('one','privacy-media-review',c.execute('SELECT document FROM privacy_media_reviews WHERE actor=?',('one',)).fetchone()[0]);legacy.pop('regions')
            c.execute('UPDATE privacy_media_reviews SET document=? WHERE actor=?',(service.seal('one','privacy-media-review',legacy),'one'))
        stale=case.call({**base,'action':'privacy_media_status'})
        self.assertEqual(stale.status_code,409)
        blocked=case.call({**base,'action':'privacy_media_attach','id':preview['id'],'digest':preview['digest']})
        self.assertEqual(blocked.status_code,409)
