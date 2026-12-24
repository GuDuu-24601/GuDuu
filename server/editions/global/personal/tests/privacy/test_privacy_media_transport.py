# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
import base64,contextlib,copy,hashlib,io,json,os,sqlite3,time,unittest
from types import SimpleNamespace
from unittest.mock import patch
from PIL import Image
import httpx
from guduu_personal.billing import task_budget; from guduu_personal.privacy import privacy_boundary as boundary; from guduu_personal.privacy import privacy_media_transport as media

class MediaTransportTests(unittest.TestCase):
    def setUp(self):
        self.db=sqlite3.connect(':memory:');self.db.row_factory=sqlite3.Row;self.addCleanup(self.db.close)
        self.db.execute('CREATE TABLE privacy_media_reviews(actor TEXT PRIMARY KEY,document TEXT)')
        self.db.execute('CREATE TABLE turns(actor,id,thread,status)');self.db.execute("INSERT INTO turns VALUES('owner','task','t','pending')")
        self.account={'thread':'t','revision':'r','enabled':True}
        @contextlib.contextmanager
        def database():yield self.db
        self.host=SimpleNamespace(database=database,account=lambda c,a:self.account,unseal=lambda a,k,d:json.loads(d))
        out=io.BytesIO();Image.new('RGB',(8,8),'black').save(out,format='PNG');raw=out.getvalue()
        self.doc={'regions':[[0,0,8,8]],'id':'1'*32,'image':base64.b64encode(raw).decode(),'digest':hashlib.sha256(raw).hexdigest(),'width':8,'height':8,'state':'approved','expires_at':time.time()+600,'thread':'t','revision':'r'};self.save()
        token=task_budget.begin(self.host,'owner','task');self.addCleanup(task_budget.end,token)
        env=patch.dict(os.environ,{'GUDUU_REQUIRE_LOCAL_PRIVACY':'1','GUDUU_REQUIRE_PRIVACY_DEVICE':'0','GUDUU_PRIVACY_GATEWAY_TOKEN_FILE':'unused'});env.start();self.addCleanup(env.stop)
        boundary.bind_actor('owner','node');self.addCleanup(boundary.clear_scope)
        self.payload={'model':'fixture','messages':[{'role':'user','content':[{'type':'text','text':'synthetic@example.invalid'},{'type':'image_url','image_url':{'url':'data:image/png;base64,'+self.doc['image'],'detail':'low'}}]}],'max_tokens':100,'stream':False}
    def save(self):self.db.execute('INSERT OR REPLACE INTO privacy_media_reviews VALUES(?,?)',('owner',json.dumps(self.doc)))
    def test_exact_approved_bytes_roundtrip_and_conservative_budget(self):
        refs=boundary.require_text_payload(self.payload)
        self.assertNotIn(self.doc['image'],json.dumps(refs));self.assertEqual(media.materialize(refs,refs),self.payload)
        self.assertEqual(media.previews(refs)[0]['sha256'],self.doc['digest']);self.assertEqual(len(media.billable_messages(refs)[-1]['content']),12000)
    def test_original_modified_foreign_stale_and_expired_rejected(self):
        bad=copy.deepcopy(self.payload);bad['messages'][0]['content'][1]['image_url']['url']='data:image/png;base64,AA=='
        with self.assertRaisesRegex(RuntimeError,'UNAPPROVED'):boundary.require_text_payload(bad)
        for key,value in [('state','pending'),('expires_at',0),('revision','other'),('thread','other')]:
            original=self.doc[key];self.doc[key]=value;self.save()
            with self.assertRaisesRegex(RuntimeError,'UNAPPROVED'):boundary.require_text_payload(self.payload)
            self.doc[key]=original;self.save()
        token=task_budget.begin(self.host,'other-owner','task')
        try:
            with self.assertRaisesRegex(RuntimeError,'UNAPPROVED'):boundary.require_text_payload(self.payload)
        finally:task_budget.end(token)
    def test_changed_reference_and_direct_reference_injection_rejected(self):
        refs=boundary.require_text_payload(self.payload);changed=copy.deepcopy(refs);changed['messages'][0]['content'][1]['sha256']='b'*64
        with self.assertRaisesRegex(RuntimeError,'CHANGED'):media.materialize(changed,refs)
        with self.assertRaisesRegex(RuntimeError,'UNAPPROVED'):boundary.require_text_payload(refs)
        self.doc['state']='pending';self.save()
        with self.assertRaisesRegex(RuntimeError,'UNAPPROVED'):media.materialize(refs,refs)
    def test_final_rewrite_rechecks_current_image(self):
        refs=boundary.require_text_payload(self.payload);raw=json.dumps(refs,ensure_ascii=False,sort_keys=True,separators=(',',':')).encode()
        response=httpx.Response(200,json={'schema':'sovereign-egress-v1','cloud_sent':False,'payload':refs,'digest':hashlib.sha256(raw).hexdigest()})
        request=httpx.Request('POST','https://provider.invalid/v1/chat/completions',json=self.payload)
        self.assertEqual(json.loads(boundary.rewrite(request,response).content),self.payload)
        self.doc['id']='2'*32;self.save()
        with self.assertRaisesRegex(RuntimeError,'CHANGED'):boundary.rewrite(request,response)

    def test_stopped_or_cross_thread_task_cannot_use_approved_image(self):
        for thread,status in [('other','pending'),('t','privacy_paused'),('t','stopped')]:
            self.db.execute('UPDATE turns SET thread=?,status=?',(thread,status))
            with self.assertRaisesRegex(RuntimeError,'UNAPPROVED'):boundary.require_text_payload(self.payload)
