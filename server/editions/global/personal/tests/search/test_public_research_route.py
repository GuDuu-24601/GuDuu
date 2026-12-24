# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
import unittest
from unittest.mock import patch
import httpx
import judgment_schema
from guduu_personal.privacy import privacy_boundary
from guduu_personal.search import public_source_discovery as discovery
import test_sessions as fixture

service = fixture.service


class PublicResearchRoute(unittest.TestCase):
    setUp = fixture.Sessions.setUp
    call = fixture.Sessions.call
    state = fixture.Sessions.state
    post = fixture.Sessions.post

    def test_explicit_primary_source_request_precedes_private_shortcut(self):
        text = ("For this research brief, read NASA first and locate the NOAA original on the "
                "2020 global temperature. Independently find each agency's original publication.")
        state = self.state()
        choice = dict(intent='reply', task_type='reasoning', difficulty='complex', public_sources_only=True)
        def research(reader, settings, generate, cancelled):
            self.assertEqual(reader.doc['memory_refs'], [])
            return 'fixture research result', {}
        with patch.object(service.privacy_tasks,'enabled',return_value=True), \
             patch.object(service.main_chat_send,'answer',side_effect=AssertionError('shortcut')), \
             patch.object(service.private_chat_context,'memories',side_effect=AssertionError('private memories')), \
             patch.object(service.conversation_judgment,'choose',return_value=choice) as choose, \
             patch.object(discovery,'answer',side_effect=research) as lookup:
            result=self.post('send',state,thread=state['thread'],id='b'*32,text=text,consent=True,send_scope='private_context')
            self.assertEqual(result.status_code,200)
            row=result.get_json()['turns'][0]
            self.assertEqual((row['reply'],row['memory_refs']),('fixture research result',[]))
            self.assertEqual(choose.call_args.args[2],[])
            lookup.assert_called_once()

    def test_missing_route_cannot_finish_as_an_unsourced_answer(self):
        state=self.state()
        with patch.object(service.privacy_tasks,'enabled',return_value=True), \
             patch.object(service.conversation_judgment,'choose',return_value=None), \
             patch.object(service.main_chat_send,'answer',side_effect=AssertionError('shortcut')), \
             patch.object(service.private_chat_context,'memories',side_effect=AssertionError('memory enrichment')), \
             patch.object(service,'generate',side_effect=AssertionError('unverified reply')):
            result=self.post('send',state,thread=state['thread'],id='c'*32,text='Compare and cite the original articles on global temperature.',consent=True,send_scope='private_context')
            row=result.get_json()['turns'][0]
            self.assertEqual(row['status'],'uncertain')
            self.assertFalse(row.get('reply'))
            self.assertFalse(row.get('memory_refs'))

    def test_public_source_routing_hint_requires_lookup_and_originals(self):
        for text in ('請查兩家機構的原文並核對數據','請比較兩份官方報告並引用原文','Find primary sources for the measurement'):
            self.assertTrue(discovery.requests_public_originals(text))
        for text in ('Read my original report','Find the original publication and email it to me',
                     'Translate the original article','Read an original poem','不要查原文，只翻譯附件'):
            self.assertFalse(discovery.requests_public_originals(text))

    def test_provider_failure_status_survives_adapter_and_status_enum(self):
        from http import HTTPStatus
        from types import SimpleNamespace
        error = RuntimeError()
        error.response = SimpleNamespace(status_code=HTTPStatus.SERVICE_UNAVAILABLE)
        self.assertIs(type(service.provider_http_status(error)), int)
        self.assertEqual(service.provider_http_status(error), 503)
        error.response = None
        error.status_code = 429
        self.assertEqual(service.provider_http_status(error), 429)
        error.status_code = True
        self.assertIsNone(service.provider_http_status(error))

    def test_unrelated_matrix_route_remains_blocked(self):
        request = httpx.Request('GET', 'http://synapse:8008/_matrix/client/v3/joined_rooms')
        with patch.object(privacy_boundary, 'require_provider_admission'), patch.object(privacy_boundary, '_scope') as scope:
            scope.get.return_value = 'test-actor'
            with self.assertRaisesRegex(RuntimeError, 'LOCAL_PRIVACY_PATH_UNSUPPORTED'):
                privacy_boundary.envelope(request)

    def test_explicit_work_and_mixed_requests_keep_normal_routing(self):
        base = dict(intent='reply', difficulty='standard', task_type='general', public_sources_only=True)
        self.assertTrue(discovery.standalone(judgment_schema.normalize(base)))
        for changed in (dict(public_sources_only=False),dict(public_sources_only='true'),
                        dict(intent='task_channel'),dict(needs_planning=True),
                        dict(read_services=['gmail']),dict(email_compose=True)):
            self.assertFalse(discovery.standalone(judgment_schema.normalize({**base, **changed})))

    def test_standalone_link_with_missing_flag_excludes_mixed_requests(self):
        url='https://primary.example/report'
        choice=dict(intent='reply')
        for text in ('請讀取 '+url+'，並引用原文', 'Read '+url+' and quote the original paragraph.'):
            self.assertTrue(discovery.standalone(choice,text),text)
        for text in ('Email '+url,'Read '+url+' and send it to my group',
                     'Read '+url+' and cite the passage about my private chat'):
            self.assertFalse(discovery.standalone(choice,text),text)
        self.assertFalse(discovery.standalone(dict(choice,email_compose=True),'Read '+url))

    def test_operating_a_page_keeps_the_cloud_browser_route(self):
        # Only the normal reply offers the cloud browser; reading a page stays on this path.
        url='https://example.com/'
        choice=dict(intent='reply', public_sources_only=True)
        for text in ('In the cloud browser, open '+url+' and click the Learn more link.',
                     'Open '+url+' and sign in for me', 'Open '+url+' and fill in the form',
                     '在雲端瀏覽器打開 '+url, '打開 '+url+' 並點擊登錄', '打開 '+url+' 然後點擊下一頁'):
            self.assertFalse(discovery.standalone(choice,text),text)
        for text in ('Read '+url, 'What is the title of '+url+' ?', '請讀取 '+url+'，並引用原文'):
            self.assertTrue(discovery.standalone(choice,text),text)

    def exercise(self, intent, supplied):
        state = self.state()
        url = 'https://primary.example/report'
        text = 'Read '+url+' and cite the passage explaining why these domains exist.' if supplied else 'Compare public assessments of a synthetic climate series.'
        choice = dict(intent=intent, task_type='reasoning', difficulty='complex',
                      web_search=not supplied)
        if not supplied: choice['public_sources_only']=True
        page = dict(status='read',source=url,read_at='2026-12-06T00:00:00Z',citation_key='abcd',
                    sha256='11'*32,paragraphs=[dict(id='P1',text='Synthetic measurement of five.')])
        async def generate(settings, history, query, thread, **kwargs):
            import task_routing
            self.assertEqual(task_routing.classify_task(query, purpose='dialogue'),
                             'reasoning' if supplied else 'general')
            self.assertEqual(task_routing.assess_difficulty(query, purpose='dialogue'),
                             'complex' if supplied else 'standard')
            self.assertEqual(history, [])
            self.assertEqual({t.name for t in settings['_read_tools']}, {'public_page_read','public_source_search'})
            return ('Verified [[web:abcd:P1]]' if supplied else 'Unsupported external claim'), {}
        with patch.object(service.conversation_judgment,'choose',return_value=choice), \
             patch('guduu_personal.goals.private_task_routing.choose',side_effect=AssertionError('unexpected channel routing')), \
             patch.object(service.confirmed_memory_index,'retrieve',side_effect=AssertionError('unexpected maintenance')), \
             patch.object(service.natural_memory,'prepare',side_effect=AssertionError('unexpected memory preparation')), \
             patch.object(service.public_page_reader,'read',return_value=page) as fetch, \
             patch.object(service,'generate',generate):
            self.assertEqual(self.post('send',state,thread=state['thread'],id='a'*32,text=text,consent=True).status_code,200)
            row=self.state()['turns'][0]
            self.assertEqual(row['status'],'succeeded' if supplied else 'uncertain',row)
            self.assertEqual(fetch.call_count,int(supplied))
            if supplied:self.assertIn('Verified [P1]',row['reply'])
            else:self.assertFalse(row.get('reply'))

    def test_single_report_classified_as_complex_execution(self):
        self.exercise('task_execution', False)

    def test_page_only_read_does_not_maintain_indexes(self):
        self.exercise('reply', True)

    def test_search_and_read_two_publishers_in_same_private_turn(self):
        import hashlib
        from guduu_personal.search import public_page_reader as pages
        first, second = 'https://alpha.example/report', 'https://beta.example/report'
        def fetch(actor, turn, url):
            if url.startswith(discovery.ENDPOINT):
                return dict(status='candidates',candidates=[dict(title='Report',url=v) for v in (first,second)])
            measurement = 'Five in 2020.' if url==first else 'Six in 2021.'
            digest=hashlib.sha256(measurement.encode()).hexdigest()
            return dict(status='read',source=url,read_at='2026-12-06T00:00:00Z',citation_key=pages.citation_key(url,digest),
                        sha256=digest,paragraphs=[dict(id='P1',text=measurement)])
        async def generate(settings, *args, **kwargs):
            tools={t.name:t for t in settings['_read_tools']}
            listing=await tools['public_source_search'].handler({'query':'synthetic measurements'})
            refs=[]
            for item in listing['candidates']:
                self.assertNotIn('url',item)
                page=await tools['public_page_read'].handler({'source_ref':item['source_ref']})
                refs.append(page['paragraphs'][0]['text']+' [[web:'+page['citation_key']+':P1]]')
            return '\n'.join(refs), {}
        choice=dict(intent='task_execution',task_type='reasoning',difficulty='complex',web_search=True,public_sources_only=True)
        with patch.object(service.conversation_judgment,'choose',return_value=choice), patch.object(service,'generate',generate), \
             patch.object(pages,'read',side_effect=fetch) as wire:
            state=self.state()
            self.post('send',state,thread=state['thread'],id='b'*32,text='Compare two public sources.',consent=True)
            row=self.state()['turns'][0]
            self.assertEqual(row['status'],'succeeded',row)
            self.assertIn('Five in 2020.',row['reply'])
            for url in (first,second):self.assertIn(url,row['reply'])
            self.assertEqual(wire.call_count,3)

    def page_confirmation(self, confirm):
        import os
        from guduu_personal.privacy import privacy_tasks
        url='https://standards.example/passage'
        turn='c'*32
        card=dict(schema='sovereign-egress-v1',id='review',scope='a'*64,target=url,
                  payload={'operation':'read'},digest='b'*64,expires_at=9999999999,
                  review_required=True,cloud_sent=False,checkpoint='c'*64)
        fetched=[]
        authorized=False
        def read(actor, identity, target):
            self.assertEqual((identity,target),(turn,url))
            if not authorized:raise privacy_tasks.PrivacyPause(card)
            fetched.append(target)
            return dict(status='read',source=url,citation_key='k',sha256='0'*64,read_at='2026-12-06T00:00:00Z',
                        paragraphs=[dict(id='P1',text='Public reference paragraph.')])
        async def generate(*args,**kwargs):
            return 'Answer [[web:k:P1]]',{}
        choice=dict(intent='reply',task_type='general',difficulty='standard',public_sources_only=True)
        with patch.dict(os.environ,{'GUDUU_REQUIRE_LOCAL_PRIVACY':'1','PERSONAL_UNIFIED_USAGE':'0'}), \
             patch.object(service.conversation_judgment,'choose',return_value=choice) as judge, \
             patch.object(service.public_page_reader,'read',side_effect=read),patch.object(service,'generate',generate), \
             patch.object(privacy_boundary,'gateway',return_value={'approved':True}):
            state=self.state()
            paused=self.post('send',state,thread=state['thread'],id=turn,text='Read '+url,consent=True).get_json()
            self.assertEqual(paused['turns'][0]['status'],'privacy_paused')
            self.assertEqual(fetched,[])
            if confirm:
                authorized=True
                done=self.post('privacy_confirm',paused,thread=paused['thread'],id=turn,review_id='review',digest='b'*64).get_json()
                self.assertEqual(done['turns'][0]['status'],'succeeded',done['turns'][0])
                self.assertIn(url,done['turns'][0]['reply'])
                self.assertEqual(fetched,[url])
            else:
                done=self.post('stop',paused,thread=paused['thread'],id=turn).get_json()
                self.assertEqual(done['turns'][0]['status'],'stopped',done)
                self.assertEqual(fetched,[])
            judge.assert_called_once()

    def test_cancel_public_page_before_fetch(self):
        self.page_confirmation(False)

    def test_resume_public_page_once_on_original_turn(self):
        self.page_confirmation(True)
