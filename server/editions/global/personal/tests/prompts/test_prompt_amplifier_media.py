# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Multimodal reservation, one-shot dispatch and source isolation regressions."""
import base64,json,unittest
from unittest.mock import Mock
from types import SimpleNamespace
from guduu_personal.prompts import prompt_amplifier_media as media
from guduu_personal.prompts import prompt_amplifier_context as context
import test_prompt_amplifier_route as route_fixture
import test_sessions as fixture
from test_video_attachments import sample
from video_attachment import read

IMAGE='data:image/jpeg;base64,'+base64.b64encode(b'\xff\xd8synthetic').decode()

class Transport(unittest.TestCase):
    def setUp(self):
        self.meter=Mock()
        self.meter.reserve.return_value=768
        self.meter.dispatch_key.return_value='dispatch'
        self.settings=dict(model='google/gemini-3.1-flash-lite',endpoint='https://fixture.invalid/v1',key='fixture',_meter=self.meter)
        self.messages=[{'role':'system','content':'test'},{'role':'user','content':json.dumps(dict(draft='Inspect',evidence={}))}]
        self.client=Mock()
        self.client.post.return_value=SimpleNamespace(content=b'{}',json=lambda:{'usage':{'total_tokens':9}})
    def call(self,items): return media.post_media(self.client,self.settings,messages=self.messages,media=items,max_tokens=768)
    def test_image_video_payload_and_conservative_reservation(self):
        video=read(sample())['video']
        self.call([('image','media:a',IMAGE),('video','media:b',video)])
        rows=self.meter.reserve.call_args.args[0]
        self.assertEqual(len(rows[-1]['content']),92000)
        self.assertNotIn('base64',json.dumps(rows))
        payload=self.client.post.call_args.kwargs['json']
        parts=payload['messages'][-1]['content']
        self.assertEqual(json.loads(parts[0]['text'])['media_order'],['media:a','media:b'])
        self.assertEqual(parts[2]['image_url']['url'],video)
        self.assertEqual(self.client.post.call_args.kwargs['headers']['Authorization'],'Bearer dispatch')
        self.meter.dispatch.assert_called_once()
        self.meter.finish.assert_any_call({'total_tokens':9})
    def test_unsupported_model_url_and_two_videos_never_reserve(self):
        for model,items in [('example-model',[('image','media:a',IMAGE)]),
                ('gpt-4o',[('video','media:a',read(sample())['video'])]),
                ('google/gemini-3.1-flash-lite',[('image','media:a','https://external.invalid/image')]),
                ('google/gemini-3.1-flash-lite',[('video','media:a',read(sample())['video'])]*2)]:
            self.settings['model']=model
            with self.subTest(model=model),self.assertRaises(ValueError): self.call(items)
        self.meter.reserve.assert_not_called();self.client.post.assert_not_called()
    def test_timeout_is_finished_once_without_retry(self):
        self.client.post.side_effect=TimeoutError()
        with self.assertRaises(TimeoutError): self.call([('image','media:a',IMAGE)])
        self.client.post.assert_called_once();self.meter.finish.assert_called_once_with()
    def test_source_guard_denial_after_reservation_is_released(self):
        self.meter.dispatch.side_effect=ValueError('CHANGED')
        with self.assertRaises(ValueError): self.call([('image','media:a',IMAGE)])
        self.client.post.assert_not_called();self.meter.finish.assert_called_once_with()

class Sources(unittest.TestCase):
    setUp=route_fixture.Route.setUp
    call=route_fixture.Route.call
    state=route_fixture.Route.state
    seed_sources=route_fixture.Route.seed_sources
    def seed_media(self,kind='image'):
        thread=self.seed_sources(kind=kind)
        with fixture.service.database() as c:
            doc=dict(kind='image',image=IMAGE,name='synthetic.jpg',width=10,height=10) if kind=='image' else dict(read(sample()),name='synthetic.mp4')
            c.execute('UPDATE attachments SET document=? WHERE actor=? AND id=?',
                (fixture.service.seal('one','attachment:'+'d'*32,doc),'one','d'*32))
        return thread
    def test_media_picker_requires_explicit_protocol_and_digest(self):
        thread=self.seed_media()
        body=dict(action='amplify_context',revision=self.initial['revision'],thread=self.initial['thread'])
        self.assertFalse(any(v['kind']=='media' for v in self.call(body).json['amplifier_context']['sources']))
        source=next(v for v in self.call(dict(body,media=True)).json['amplifier_context']['sources'] if v['kind']=='media')
        self.assertNotIn('base64',source['text'])
        selection=dict(self.body,context_media=[{k:source[k] for k in ('id','thread','sha256')}])
        with fixture.service.database() as c:
            account=fixture.service.account(c,'one')
            self.assertEqual(context.resolve_media(fixture.service,c,'one',selection,account),[('image','media:'+'d'*32,IMAGE)])
            self.assertEqual(context.resolve_sources(fixture.service,c,'one',selection,account)[0][0],'media:'+'d'*32)
            with self.assertRaises(fixture.service.Rejected): context.resolve_media(fixture.service,c,'two',selection,account)
            row=c.execute('SELECT document FROM attachments WHERE actor=? AND id=?',('one','d'*32)).fetchone()
            doc=fixture.service.unseal('one','attachment:'+'d'*32,row['document']);doc['image']=IMAGE+'AA=='
            c.execute('UPDATE attachments SET document=? WHERE actor=? AND id=?',(fixture.service.seal('one','attachment:'+'d'*32,doc),'one','d'*32))
            with self.assertRaises(fixture.service.Rejected): context.resolve_media(fixture.service,c,'one',selection,account)
    def test_video_is_bound_and_local_or_silent_cannot_expand_scope(self):
        self.seed_media('video')
        body=dict(action='amplify_context',revision=self.initial['revision'],thread=self.initial['thread'],media=True)
        source=next(v for v in self.call(body).json['amplifier_context']['sources'] if v['kind']=='media')
        self.assertEqual(source['media_kind'],'video')
        self.assertFalse(context.selections(dict(mode='silent',context_media=[{k:source[k] for k in ('id','thread','sha256')}])))
