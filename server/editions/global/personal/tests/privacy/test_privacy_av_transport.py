# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
import base64,contextlib,copy,hashlib,json,os,sqlite3,time,unittest
from types import SimpleNamespace
from unittest.mock import patch
from guduu_personal.billing import task_budget; from guduu_personal.privacy import privacy_boundary as boundary; from guduu_personal.privacy import privacy_media_transport as media
from test_privacy_av import audio

class AVTransportTests(unittest.TestCase):
    def setUp(self):
        self.db=sqlite3.connect(':memory:');self.db.row_factory=sqlite3.Row;self.addCleanup(self.db.close)
        self.db.execute('CREATE TABLE privacy_av_reviews(actor TEXT PRIMARY KEY,document TEXT)')
        self.db.execute('CREATE TABLE turns(actor,id,thread,status)');self.db.execute("INSERT INTO turns VALUES('owner','task','t','pending')")
        self.account={'thread':'t','revision':'r','enabled':True}
        @contextlib.contextmanager
        def database():yield self.db
        self.host=SimpleNamespace(database=database,account=lambda c,a:self.account,unseal=lambda a,k,d:json.loads(d))
        token=task_budget.begin(self.host,'owner','task');self.addCleanup(task_budget.end,token)
        env=patch.dict(os.environ,{'GUDUU_REQUIRE_LOCAL_PRIVACY':'1','GUDUU_REQUIRE_PRIVACY_DEVICE':'0','GUDUU_PRIVACY_GATEWAY_TOKEN_FILE':'unused','GUDUU_PRIVACY_AUDIO_MODELS':'fixture'});env.start();self.addCleanup(env.stop)
        boundary.bind_actor('owner','node');self.addCleanup(boundary.clear_scope);self.select('wav')
    def select(self,kind):
        from guduu_personal.privacy import privacy_av_transport as transport
        raw=audio() if kind=='wav' else b'\x00\x00\x00\x18ftypisom-contract-fixture'
        self.doc={'id':('1' if kind=='wav' else '2')*32,'format':kind,'mime':'audio/wav' if kind=='wav' else 'video/mp4','duration':1,'data':base64.b64encode(raw).decode(),'digest':hashlib.sha256(raw).hexdigest(),'state':'approved','expires_at':time.time()+600,'thread':'t','revision':'r'};self.save()
        self.payload={'model':'fixture','messages':[{'role':'user','content':[{'type':'text','text':'synthetic@example.invalid'},transport.wire(self.doc)]}],'max_tokens':100,'stream':False}
    def save(self):self.db.execute('INSERT OR REPLACE INTO privacy_av_reviews VALUES(?,?)',('owner',json.dumps(self.doc)))
    def test_exact_media_roundtrip_review_and_conservative_budget(self):
        for kind in ('wav','mp4'):
            self.select(kind);refs=boundary.require_text_payload(self.payload)
            self.assertNotIn(self.doc['data'],json.dumps(refs));self.assertEqual(media.materialize(refs,refs),self.payload)
            self.assertEqual(media.previews(refs)[0]['data'],self.doc['data']);self.assertEqual(len(media.billable_messages(refs)[-1]['content']),80000)
    def test_managed_audio_admits_only_registered_ticket_for_allowed_model_and_endpoint(self):
        import httpx
        from guduu_personal.privacy import privacy_av_transport as transport
        endpoint = 'https://provider.invalid/v1'
        url = endpoint + '/chat/completions'
        ticket = 'guduu-route.synthetic'
        route = {'actual_model':'fixture', 'model':ticket}
        boundary._routes.get()[ticket] = (url, 'fixture', 'bound-scope')
        req = httpx.Request('POST', url, json=dict(self.payload, model=ticket))
        reviewed = boundary.envelope(req)['payload']
        self.assertTrue(transport.compatible_route(endpoint, route))
        self.assertFalse(transport.compatible_route('https://other.invalid/v1', route))
        self.assertFalse(transport.compatible_route(endpoint, dict(route, actual_model='unknown')))
        self.assertFalse(transport.compatible_route(endpoint, dict(route, model=ticket+'-changed')))
        self.assertEqual(reviewed['model'], 'fixture')
        self.assertNotIn(ticket, json.dumps(reviewed))
        self.assertEqual(media.materialize(reviewed, reviewed), self.payload)
        with patch.dict(os.environ, {'GUDUU_PRIVACY_AUDIO_MODELS':''}):
            self.assertFalse(transport.compatible_route(endpoint, route))
            with self.assertRaisesRegex(RuntimeError, 'AUDIO_MODEL_UNSUPPORTED'):
                boundary.envelope(req)

    def test_unconfirmed_expired_foreign_revision_replaced_and_stopped_fail(self):
        for kind in ('wav','mp4'):
            self.select(kind);refs=boundary.require_text_payload(self.payload)
            for key,value in [('state','pending'),('expires_at',0),('revision','other'),('thread','other')]:
                old=self.doc[key];self.doc[key]=value;self.save()
                with self.assertRaises(RuntimeError):boundary.require_text_payload(self.payload)
                self.doc[key]=old;self.save()
            old=self.doc['data'];self.doc['data']='AAAA';self.save()
            with self.assertRaises(RuntimeError):media.materialize(refs,refs)
            self.doc['data']=old;self.save()
            self.db.execute("UPDATE turns SET status='stopped'")
            with self.assertRaises(RuntimeError):boundary.require_text_payload(self.payload)
            self.db.execute("UPDATE turns SET status='pending'")
    def test_reference_injection_changed_duration_and_wrong_model_rejected(self):
        refs=boundary.require_text_payload(self.payload)
        with self.assertRaises(RuntimeError):boundary.require_text_payload(refs)
        changed=copy.deepcopy(refs);changed['messages'][0]['content'][1]['duration']=2
        with self.assertRaises(RuntimeError):media.materialize(changed,refs)
        with patch.dict(os.environ,{'GUDUU_PRIVACY_AUDIO_MODELS':''}):
            with self.assertRaisesRegex(RuntimeError,'AUDIO_MODEL_UNSUPPORTED'):boundary.require_text_payload(self.payload)
    def test_wire_audio_uses_audio_part_and_video_preserves_existing_wire(self):
        import ast
        from pathlib import Path
        tree=ast.parse((Path(__file__).resolve().parents[2] / 'guduu_personal/models/runtime.py').read_text());cls=next(n for n in tree.body if isinstance(n,ast.ClassDef) and n.name=='SingleCall');method=next(n for n in cls.body if isinstance(n,ast.FunctionDef) and n.name=='_wire_messages')
        class Base:
            def _wire_messages(self,*a):return [{'role':'user','content':'synthetic'}]
        ns={'Base':Base};node=ast.ClassDef(name='Wire',bases=[ast.Name(id='Base',ctx=ast.Load())],keywords=[],body=[method],decorator_list=[])
        exec(compile(ast.fix_missing_locations(ast.Module(body=[node],type_ignores=[])),'fixture','exec'),ns)
        instance=ns['Wire']();instance.pictures=['data:audio/wav;base64,AAAA'];instance.picture_detail='low'
        self.assertEqual(instance._wire_messages([],False)[0]['content'][1],{'type':'input_audio','input_audio':{'data':'AAAA','format':'wav'}})

    def test_retained_media_reopen_cannot_bypass_disabled_gateway(self):
        from guduu_personal.search import authorized_read_tools; from guduu_personal.files import retained_files
        reader=SimpleNamespace(active_media={'id':{'id':'id'}},app=self.host,actor='owner')
        with patch.object(retained_files,'load',return_value={'privacy_av':True,'kind':'audio'}),patch.dict(os.environ,{'GUDUU_REQUIRE_LOCAL_PRIVACY':'0'}):
            # Locate the reader without depending on its construction/services.
            cls=next(v for v in vars(authorized_read_tools).values() if isinstance(v,type) and 'media' in vars(v) and 'file' in vars(v))
            with self.assertRaisesRegex(RuntimeError,'GATEWAY_UNAVAILABLE'):cls.media(reader)
