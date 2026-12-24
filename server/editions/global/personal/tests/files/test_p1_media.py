# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
import asyncio
import json
import unittest
from unittest.mock import Mock,patch
import test_authorized_read_tools as fixture
from guduu_personal.files import retained_files
from guduu_personal.goals import goal_planning
from guduu_personal.context import conversation_judgment as judgment
from guduu_personal.execution import planning_transport

service=fixture.service

class Files(fixture.HistoryTools):
    def file_fixture(self,identifier='c'*32,kind='text',actor='one',turn='a'*32,thread='old',name=None):
        self.add(turn,'Retained attachment source',actor=actor,thread=thread)
        doc={'id':identifier,'name':name or ('brief.txt' if kind=='text' else 'chart.jpg'),'kind':kind,
             'text':'Extracted source text '*300 if kind=='text' else '', 'digest':'fixture', 'image':'data:image/jpeg;base64,fixture'}
        with service.database() as c:
            service.attachments.install(c)
            c.execute('INSERT OR REPLACE INTO attachments VALUES(?,?,?,?,?,?)',(actor,identifier,thread,turn,100,service.seal(actor,'attachment:'+identifier,doc)))
        return doc

    def test_filename_search_pages_matches_and_can_read_returned_id(self):
        self.enable()
        for n in range(25):self.file_fixture(f'{n+1:032x}',turn=f'{n+100:032x}',name=f'Project-中文-{n}.MD')
        self.file_fixture('d'*32,actor='two',turn='b'*32,name='Project-中文-private.MD')
        reader=self.reader();first=reader.files({'query':'PROJECT-中文'})
        self.assertEqual(len(first['items']),20);self.assertTrue(first['partial'])
        self.assertEqual(first['matched_count'],25);self.assertEqual(first['next_offset'],'20')
        second=reader.files({'query':'project-中文','offset':'20'})
        self.assertEqual(len(second['items']),5);self.assertFalse(second['partial'])
        self.assertTrue(reader.file({'id':second['items'][0]['id']})['text'])
        self.assertNotIn('d'*32,{v['id'] for v in first['items']+second['items']})
        restored=self.reader()
        with patch.object(retained_files,'index_snapshot',side_effect=AssertionError('repeated scan')):
            self.assertEqual(restored.files({'query':'PROJECT-中文'}),first)

    def test_scan_limit_is_explicit_even_when_no_name_matches(self):
        self.enable()
        for n in range(201):self.file_fixture(f'{n+1:032x}',turn=f'{n+1000:032x}',name=f'file-{n}.md')
        result=self.reader().files({'query':'not-found'})
        self.assertEqual(result['items'],[]);self.assertTrue(result['partial'])
        self.assertIsNone(result['next_offset']);self.assertEqual(result['indexed_count'],200)
        self.assertEqual(result['coverage'],'latest_200_eligible_uploads')
        self.assertIn('does not prove absence',result['limitations'])

    def test_empty_index_still_requires_current_opt_in_and_query_boundary(self):
        reader=self.reader()
        with self.assertRaisesRegex(ValueError,'REQUIRES_OPT_IN'):reader.files({})
        self.setUp();self.enable();reader=self.reader()
        self.assertEqual(reader.files({})['items'],[])
        for query in (None, [], 'a'*121):
            with self.assertRaisesRegex(ValueError,'INVALID_QUERY'):reader.files({'query':query})
        with service.database() as c:
            account=service.account(c,'one');account['history_recall']['enabled']=False;service.save(c,'one',account)
        with self.assertRaisesRegex(ValueError,'REQUIRES_OPT_IN'):reader.files({'query':'private'})

    def test_file_read_is_paginated_and_owner_scoped(self):
        self.enable();self.file_fixture();self.file_fixture('d'*32,actor='two',turn='b'*32)
        reader=self.reader();items=reader.files({})['items'];self.assertEqual(len(items),1)
        value=reader.file({'id':'c'*32});self.assertEqual(len(value['text']),4000);self.assertEqual(value['next_offset'],'4000')
        self.assertNotIn('image',value)
        self.assertTrue(reader.file({'id':'c'*32,'offset':'4000'})['text'])
        with self.assertRaises(ValueError):reader.file({'id':'d'*32})
        with self.assertRaises(ValueError):reader.file({'id':'c'*32,'offset':'../x'})

    def test_media_enters_only_after_replayed_tool_action_on_resume(self):
        self.enable();self.file_fixture(kind='image');reader=self.reader();reader.files({});reader.file({'id':'c'*32})
        self.assertEqual(reader.media()[0]['image'],'data:image/jpeg;base64,fixture')
        resumed=self.reader();self.assertEqual(resumed.media(),[])
        resumed.file({'id':'c'*32});self.assertEqual(len(resumed.media()),1)
        with service.database() as c:c.execute('INSERT INTO deleted_conversations(actor,id,deleted) VALUES(?,?,?)',('one','old',100))
        with self.assertRaisesRegex(RuntimeError,'TOOL_SOURCE_CHANGED'):resumed.media()

    def test_file_replacement_and_opt_out_revoke_cached_content(self):
        self.enable();doc=self.file_fixture();reader=self.reader();reader.files({});reader.file({'id':doc['id']})
        with service.database() as c:
            doc['text']='Changed';c.execute('UPDATE attachments SET document=? WHERE actor=? AND id=?',(service.seal('one','attachment:'+doc['id'],doc),'one',doc['id']))
        with self.assertRaisesRegex(RuntimeError,'TOOL_SOURCE_CHANGED'):reader.check()
        reader=self.reader()
        with service.database() as c:
            a=service.account(c,'one');a['history_recall']['enabled']=False;service.save(c,'one',a)
        with self.assertRaisesRegex(RuntimeError,'TOOL_SOURCE_CHANGED'):reader.file({'id':doc['id']})

class Planning(unittest.TestCase):
    def test_media_reaches_planner_and_router_but_never_supplies_user_authority(self):
        image={'id':'file','kind':'image','image':'data:image/jpeg;base64,fixture'}
        response=Mock(status_code=200,content=b'fixture')
        response.json.return_value={'choices':[{'finish_reason':'stop','message':{'content':json.dumps({**judgment.fallback(),'goal':None})}}]}
        with patch.object(planning_transport,'post',return_value=response) as post:
            goal_planning.plan({},'Plan from this chart',[],[],[],source_files=[image])
        self.assertEqual(post.call_args.kwargs['files'],[image])
        self.assertIn('Actual uploaded images/video',post.call_args.kwargs['messages'][0]['content'])
        self.assertIn('latest user message',post.call_args.kwargs['messages'][0]['content'])
        with patch.object(planning_transport,'post',return_value=response) as post:
            judgment.choose({},'Hello',[],routing_only=True,source_files=[image])
        self.assertEqual(post.call_args.kwargs['files'],[image])
