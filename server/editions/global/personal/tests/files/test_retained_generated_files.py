# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
import hashlib
from unittest.mock import patch
import test_authorized_read_tools as fixture
from guduu_personal.files import retained_generated_files as generated
service=fixture.service

class Generated(fixture.HistoryTools):
    def artifact(self,turn='a'*32,actor='one',thread='old',content='hello '*1000,kind='md'):
        self.add(turn,'file source',actor=actor,thread=thread)
        item=dict(name='報告.'+kind,format=kind,content=content,size=len(content.encode()),digest=hashlib.sha256(content.encode()).hexdigest())
        with service.database() as c:
            c.execute('UPDATE turns SET document=? WHERE actor=? AND id=?',(service.seal(actor,turn,{'generated_file':item}),actor,turn))
        return item

    def test_search_read_resume_and_foreign_owner(self):
        self.enable();self.artifact();self.artifact('b'*32,actor='two')
        reader=self.reader();result=reader.generated_list({'query':'報告.MD'})
        self.assertEqual(len(result['items']),1);self.assertFalse(result['partial'])
        identity=result['items'][0]['id'];first=reader.generated_read({'id':identity})
        self.assertEqual(len(first['text']),4000);self.assertEqual(first['next_offset'],'4000')
        self.assertEqual(len(reader.generated_read({'id':identity,'offset':'4000'})['text']),2000)
        with patch.object(generated,'snapshot',side_effect=AssertionError('repeated scan')):
            self.assertEqual(self.reader().generated_list({'query':'報告.MD'}),result)
        with self.assertRaises(ValueError):reader.generated_read({'id':'f'*32})

    def test_revocation_deletion_and_replacement_block_saved_results(self):
        for change in ('revoke','delete','replace'):
            with self.subTest(change=change):
                self.setUp();self.enable();item=self.artifact();reader=self.reader()
                identity=reader.generated_list({})['items'][0]['id'];reader.generated_read({'id':identity})
                with service.database() as c:
                    if change=='revoke':
                        account=service.account(c,'one');account['history_recall']['enabled']=False;service.save(c,'one',account)
                    elif change=='delete':c.execute('INSERT INTO deleted_conversations VALUES(?,?,?)',('one','old',100))
                    else:
                        item['content']='changed';c.execute('UPDATE turns SET document=? WHERE actor=? AND id=?',(service.seal('one','a'*32,{'generated_file':item}),'one','a'*32))
                with self.assertRaisesRegex(RuntimeError,'TOOL_SOURCE_CHANGED'):reader.generated_read({'id':identity})

    def test_corruption_and_unsupported_are_not_content(self):
        self.enable();item=self.artifact(content='bad');item['digest']='0'*64
        with service.database() as c:c.execute('UPDATE turns SET document=? WHERE actor=? AND id=?',(service.seal('one','a'*32,{'generated_file':item}),'one','a'*32))
        reader=self.reader();identity=reader.generated_list({})['items'][0]['id']
        with self.assertRaisesRegex(ValueError,'FILE_INTEGRITY_FAILED'):reader.generated_read({'id':identity})
        result=generated.excerpt(dict(name='document.pdf',format='pdf'),0)
        self.assertFalse(result['content_read']);self.assertNotIn('text',result)

    def test_partial_no_match_and_opt_in(self):
        with self.assertRaisesRegex(ValueError,'REQUIRES_OPT_IN'):self.reader().generated_list({})
        self.setUp();self.enable()
        for n in range(101):self.add(f'{n:032x}','ordinary message')
        result=self.reader().generated_list({'query':'missing'})
        self.assertTrue(result['partial']);self.assertEqual(result['items'],[]);self.assertEqual(result['scanned_turns'],100)
        with self.assertRaises(ValueError):self.reader().generated_list({'query':'x'*121})

    def test_byte_limit_skips_oversized_turn_and_reports_partial(self):
        self.enable();self.artifact();reader=self.reader()
        with patch.object(generated,'eligible',return_value=[{'bytes':16*1024*1024+1}]):
            result=reader.generated_list({})
        self.assertTrue(result['partial']);self.assertEqual(result['scanned_turns'],0)

    def test_bundle_sources_decode_once_per_check_and_refresh_on_next_check(self):
        self.enable();item=self.artifact()
        doc={'generated_file':item,'file_bundle':[{'state':'succeeded','generated_file':dict(item,name='second.md')}]}
        with service.database() as c:
            c.execute('UPDATE turns SET document=? WHERE actor=? AND id=?',(service.seal('one','a'*32,doc),'one','a'*32))
        reader=self.reader();items=reader.generated_list({})['items']
        self.assertEqual(len(items),2)
        for item in items:reader.generated_read({'id':item['id']})
        original=service.unseal
        decoded=[]
        def record(actor,kind,value):
            if kind=='a'*32:decoded.append(kind)
            return original(actor,kind,value)
        with patch.object(service,'unseal',side_effect=record):
            reader.check();self.assertEqual(len(decoded),1)
            reader.check();self.assertEqual(len(decoded),2)
        with service.database() as c:c.execute('INSERT INTO deleted_conversations VALUES(?,?,?)',('one','old',100))
        with self.assertRaisesRegex(RuntimeError,'TOOL_SOURCE_CHANGED'):reader.check()
