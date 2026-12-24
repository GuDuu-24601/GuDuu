# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Exact source selection, scope isolation and durable file revision lineage."""
import copy
import ast
import hashlib
import json
import sqlite3
import types
import unittest
from pathlib import Path

from guduu_personal.files import attachments
from guduu_personal.files import file_versions
from guduu_personal.files import generated_files


class Rejected(Exception):
    def __init__(self, code, status=400):
        self.code = code
        super().__init__(code)


class NamedFileRevisionTests(unittest.TestCase):
    def setUp(self):
        self.c = sqlite3.connect(':memory:')
        self.c.row_factory = sqlite3.Row
        self.c.execute('CREATE TABLE turns(actor TEXT, thread TEXT, id TEXT, status TEXT, document TEXT)')
        self.api = types.SimpleNamespace(Rejected=Rejected, attachments=attachments,
            seal=lambda actor, key, doc: json.dumps(doc),
            unseal=lambda actor, key, doc: json.loads(doc))
        self.text = '# 紙橋讀書會預算 F4\n10人，飲品120元、材料80元，總計200元、人均20元\n原版標記：F4-青橋'
        self.file = {'name':'flow_f4_budget.md','format':'md','content':self.text,
            'size':len(self.text.encode()),'digest':hashlib.sha256(self.text.encode()).hexdigest()}
        self.doc = {'generated_file':self.file}
        self.turn = {'id':'a'*32,'status':'succeeded','generated_file':generated_files.projection(self.doc,'succeeded')}
        self.c.execute('INSERT INTO turns VALUES (?,?,?,?,?)',('owner','thread','a'*32,'succeeded',json.dumps(self.doc)))
        self.request = '請在上面的 flow_f4_budget.md 原版基礎上生成第二版可下載 Markdown：人數改為8人，保留原版並關聯父版本。'

    def resolve(self, text=None, turns=None, actor='owner', thread='thread'):
        return generated_files.named_revision_source(self.api,self.c,actor,thread,
            text if text is not None else self.request,turns if turns is not None else [self.turn])

    def test_live_request_supplies_exact_original_and_persists_for_resume(self):
        source = self.resolve()[0]
        self.assertEqual(source['text'],self.text)
        self.assertEqual(generated_files.edit_format([source]),'md')
        self.assertEqual(source['source_turn'],'a'*32)
        self.c.execute('UPDATE attachments SET turn_id=?',('b'*32,))
        resumed = attachments.resumed(self.api,self.c,'owner','thread','b'*32,[attachments.metadata(source)])
        self.assertEqual(resumed,[source])
        self.assertEqual(json.loads(self.c.execute('SELECT document FROM turns').fetchone()[0]),self.doc)

    def test_real_app_route_resolves_only_new_unattached_file_requests(self):
        tree=ast.parse((Path(__file__).resolve().parents[2] / 'guduu_personal/chat/admission.py').read_text())
        route=next(n for n in ast.walk(tree) if isinstance(n,ast.If)
                   and any(isinstance(x,ast.Call) and isinstance(x.func,ast.Attribute)
                           and x.func.attr=='named_revision_source' for x in ast.walk(n))
                   and ast.unparse(n.test)=='not files and (not report_kind) and (not retry) and (not resuming)')
        import sys
        from unittest.mock import Mock
        for key,value in [(None,None),('files',[{'id':'existing'}]),('retry',{'turn':'old'}),('resuming',True),('report_kind','summary')]:
            helper=Mock(return_value=[{'id':'source'}])
            ns=dict(files=[],report_kind=None,retry=None,resuming=False,generated_files=types.SimpleNamespace(named_revision_source=helper),sys=sys,__name__=__name__,c=self.c,actor='owner',a={'thread':'thread'},text=self.request,current={'turns':[self.turn]})
            ns['host'] = types.SimpleNamespace(**ns)
            if key:ns[key]=value
            exec(compile(ast.Module(body=[route],type_ignores=[]),'app.py','exec'),ns)
            self.assertEqual(helper.call_count,0 if key else 1)

    def test_actual_provenance_creates_second_version_without_overwriting_original(self):
        source = self.resolve()[0]
        _, artifact = generated_files.render(json.dumps({'name':'flow_f4_v2.md','content':'8人，人均25元'}),'md',[source])
        doc2 = {'text':self.request,'attachments':[attachments.metadata(source)],'generated_file':artifact}
        turn2 = {'id':'b'*32,'status':'succeeded','generated_file':generated_files.projection(doc2,'succeeded')}
        turns = [copy.deepcopy(self.turn),turn2]
        file_versions.decorate(turns,{'a'*32:self.doc,'b'*32:doc2})
        self.assertFalse(turns[0]['generated_file']['version']['latest'])
        self.assertTrue(turns[0]['generated_file']['version']['original'])
        v = turn2['generated_file']['version']
        self.assertEqual(v['number'],2)
        self.assertEqual(v['source']['turn'],'a'*32)
        self.assertTrue(v['source_available'])

    def test_does_not_search_other_account_or_thread(self):
        for actor,thread in [('other','thread'),('owner','other')]:
            with self.subTest(actor=actor,thread=thread),self.assertRaises(Rejected):
                self.resolve(actor=actor,thread=thread)

    def test_ordinary_mentions_missing_files_and_paths_do_not_attach(self):
        for text in ['請解釋 flow_f4_budget.md 的文件擴展名','請修改 missing.md',
                     '請修改 /tmp/flow_f4_budget.md','請修改 https://example.com/flow_f4_budget.md',
                     '請修改 prefix_flow_f4_budget.md','請修改上面的文檔',
                     '不要修改 flow_f4_budget.md','Do not edit flow_f4_budget.md',
                     '不要修改 flow_f4_budget.md；請修改 missing.md']:
            with self.subTest(text=text):self.assertEqual(self.resolve(text),[])

    def test_ambiguous_matching_sources_fail_closed(self):
        with self.assertRaises(Rejected):self.resolve(turns=[self.turn,{**self.turn,'id':'b'*32}])

    def test_only_successful_current_projection_is_eligible(self):
        self.assertEqual(self.resolve(turns=[{**self.turn,'status':'uncertain'}]),[])
        self.assertEqual(self.resolve(turns=[]),[])
        self.c.execute("UPDATE turns SET status='stopped'")
        with self.assertRaises(Rejected):self.resolve()

    def test_changed_or_corrupt_bytes_not_sent(self):
        for mutate in [lambda f:f.update(content='tampered'),lambda f:f.update(digest='bad'),
                       lambda f:f.update(name='other.md'),lambda f:f.update(content='x'*12001)]:
            doc=copy.deepcopy(self.doc);mutate(doc['generated_file'])
            self.c.execute('UPDATE turns SET document=?',(json.dumps(doc),))
            with self.assertRaises(Rejected):self.resolve()

    def test_bundle_source_retains_exact_index(self):
        doc={'file_bundle':[{'state':'succeeded','generated_file':self.file}]}
        self.c.execute('UPDATE turns SET document=?',(json.dumps(doc),))
        turn={'id':'a'*32,'status':'succeeded','file_bundle':[{'generated_file':self.turn['generated_file']}]}
        self.assertEqual(self.resolve(turns=[turn])[0]['source_file_index'],0)

    def tearDown(self):self.c.close()

if __name__=='__main__':unittest.main()
