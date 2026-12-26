# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
import asyncio
import copy
import json
import unittest
from unittest.mock import patch

from guduu_personal.search import authorized_read_tools as reads
from guduu_personal.memory import history_recall
import test_history_recall as fixture

service = fixture.service


class HistoryTools(fixture.Recall):
    def reader(self):
        identity = 'e' * 32
        with service.database() as c:
            row=c.execute('SELECT document FROM turns WHERE actor=? AND id=?',('one',identity)).fetchone()
            doc=service.unseal('one',identity,row['document']) if row else {}
            if not row:
                c.execute('INSERT INTO turns(actor,id,thread,status,created,document) VALUES(?,?,?,?,?,?)',
                          ('one',identity,'current','pending',2000,service.seal('one',identity,doc)))
        return reads.Reads(service,'one',identity,'current',doc)

    def test_tool_reads_old_owner_text_only_and_persists_before_next_step(self):
        self.enable();self.add('a'*32,'cobalt original user text')
        self.add('b'*32,'cobalt foreign','two')
        for n in range(210):self.add(f'{n+100:032x}','recent irrelevant',created=1000+n)
        reader=self.reader()
        with service.app.test_request_context():tools=reader.tools({'history_recall':True})
        tool=next(t for t in tools if t.name=='history_search')
        result=asyncio.run(tool.handler({'query':'cobalt'}))
        self.assertEqual(len(result['matches']),1)
        self.assertEqual(result['matches'][0]['text'],'cobalt original user text')
        restored=self.reader()
        with patch.object(history_recall,'search',side_effect=AssertionError('replayed search')):
            self.assertEqual(restored.history({'query':'cobalt'}),result)
        self.assertEqual(restored.results,reader.results)

    def test_delete_after_tool_read_blocks_dispatch_and_delivery(self):
        self.enable();self.add('a'*32,'cobalt original');reader=self.reader()
        reader.history({'query':'cobalt'})
        with service.database() as c:
            c.execute('INSERT INTO deleted_conversations(actor,id,deleted) VALUES(?,?,?)',('one','old',100))
            self.assertFalse(reads.fresh(service,c,'one',service.account(c,'one'),reader.results))
        with self.assertRaisesRegex(RuntimeError,'TOOL_SOURCE_CHANGED'):reader.check()
        with self.assertRaisesRegex(RuntimeError,'TOOL_SOURCE_CHANGED'):self.reader().history({'query':'cobalt'})

    def test_forget_or_disable_blocks_cached_results(self):
        for mode in ('forget','disable'):
            with self.subTest(mode=mode):
                self.setUp();self.enable();self.add('a'*32,'cobalt original');reader=self.reader()
                reader.history({'query':'cobalt'})
                with service.database() as c:
                    a=service.account(c,'one')
                    if mode=='forget':a['memory_suppressed']=['new suppression']
                    else:a['history_recall']['enabled']=False
                    service.save(c,'one',a)
                with self.assertRaisesRegex(RuntimeError,'TOOL_SOURCE_CHANGED'):reader.check()

    def test_opt_in_and_argument_boundary(self):
        reader=self.reader()
        with service.app.test_request_context():self.assertNotIn('history_search',[t.name for t in reader.tools({})])
        with self.assertRaisesRegex(ValueError,'REQUIRES_OPT_IN'):reader.history({'query':'cobalt'})
        with service.app.test_request_context():tool=next(t for t in reader.tools({'history_recall':True}) if t.name=='history_search')
        with self.assertRaises(ValueError):tool.validate({'query':'cobalt','actor':'two'})

    def test_rejected_source_not_reintroduced_and_snapshot_not_refreshed(self):
        self.enable();self.add('a'*32,'cobalt original')
        with service.database() as c:
            item=history_recall.search(service,c,'one',service.account(c,'one'),'cobalt')[0]
            c.execute('INSERT OR REPLACE INTO personal_associations VALUES(?,?,?,?,?,?,?)',('one','current',item['id'],item['revision'],'rejected',100,'unused'))
        reader=self.reader();self.assertEqual(reader.history({'query':'cobalt'})['matches'],[])
        self.add('b'*32,'cobalt later source',created=3000)
        self.assertEqual(self.reader().history({'query':'cobalt'})['matches'],[])

    def test_feed_uses_existing_fixed_sources_and_details_cannot_fetch_url(self):
        reader=self.reader()
        feed={'checked_at':123,'sources':[{'id':'bbc-tech','status':'stale'}],
              'items':[{'id':'article','title':'Source title','source':'BBC','summary':'Summary',
                        'url':'https://example.com/article','stale':True}]}
        with patch.object(reads.external_feed,'handle',return_value={'external_feed':feed}) as fetch:
            result=reader.feed({});reader.feed({})
        fetch.assert_called_once_with(service,'one',{'action':'external_feed','revision':''})
        self.assertTrue(result['items'][0]['stale'])
        self.assertEqual(reader.feed_detail({'id':'article'})['item']['summary'],'Summary')
        self.assertIsNone(reader.feed_detail({'id':'https://private.invalid'})['item'])
        self.assertEqual(self.reader().feed({}),result)

    def test_tasks_use_guarded_adapter_and_recheck_after_access_revocation(self):
        reader=self.reader()
        source={'title':'Task','text':json.dumps({'lifecycle':'active','execution':{'state':'stopped'},'checked_at':123})}
        with patch.object(reads.task_reports,'collect',return_value=([source],True,['!owner'])) as collect,patch.object(reads.task_reports,'authorize') as authorize:
            result=reader.tasks({})
            self.assertTrue(result['limited'])
            self.assertEqual(reader.task_detail({'id':'0'})['item']['details']['execution']['state'],'stopped')
            self.assertIsNone(reader.task_detail({'id':'foreign'})['item'])
            self.assertEqual(self.reader().tasks({}),result)
            collect.assert_called_once()
            self.assertIn('!owner',authorize.call_args.args[2])
        with patch.object(reads.task_reports,'authorize',side_effect=RuntimeError('REVOKED')):
            with self.assertRaisesRegex(RuntimeError,'REVOKED'):self.reader().task_detail({'id':'0'})

    def test_real_chat_delivers_tool_result_and_discards_if_source_deleted(self):
        for revoke in (False,True):
            with self.subTest(revoke=revoke):
                self.setUp();self.enable();self.add('b'*32,'cobalt source')
                state=self.state()
                async def generate(settings,*args,**kwargs):
                    tool=next(t for t in settings['_read_tools'] if t.name=='history_search')
                    result=await tool.handler({'query':'cobalt'})
                    self.assertEqual(result['matches'][0]['text'],'cobalt source')
                    if revoke:
                        with service.database() as c:c.execute('INSERT INTO deleted_conversations(actor,id,deleted) VALUES(?,?,?)',('one','old',100))
                    return 'Based on cobalt source',{}
                config={'endpoint':'unused','key':'fixture','model':'fixture','_optional_dispatch':('tools',),'_step_settings':lambda:{}}
                with patch.object(service,'model_settings',side_effect=lambda *args,**kwargs:dict(config)),patch.object(service,'generate',generate):
                    response=self.call(dict(action='send',revision=state['revision'],thread=state['thread'],id='a'*32,text='Recall cobalt',consent=True))
                row=response.json['turns'][0]
                if revoke:self.assertNotEqual(row['status'],'succeeded');self.assertFalse(row.get('reply'))
                else:self.assertEqual(row['status'],'succeeded');self.assertEqual(row['reply'],'Based on cobalt source')
                with service.database() as c:
                    saved=c.execute('SELECT document FROM turns WHERE actor=? AND id=?',('one','a'*32)).fetchone()
                    self.assertNotIn('authorized_read_results',service.unseal('one','a'*32,saved['document']))

    def test_new_rejection_invalidates_used_history(self):
        self.enable();self.add('a'*32,'cobalt source');reader=self.reader();reader.history({'query':'cobalt'})
        source=next(iter(reader.results.values()))['sources'][0]
        with service.database() as c:
            c.execute('INSERT OR REPLACE INTO personal_associations VALUES(?,?,?,?,?,?,?)',('one','current',source['id'],source['revision'],'rejected',100,'unused'))
        with self.assertRaisesRegex(RuntimeError,'TOOL_SOURCE_CHANGED'):reader.check()

    def test_task_permission_failure_returns_recovery_without_old_contents(self):
        reader=self.reader()
        with patch.object(reads.task_reports,'collect',side_effect=service.Rejected('FORBIDDEN',403)):
            value=reader.tasks({})
        self.assertEqual(value['state'],'unavailable');self.assertEqual(value['items'],[])
        self.assertIn('recovery',value);self.assertNotIn('tasks',reader.results)


class NumberTool(fixture.Recall):
    def reader(self):
        return HistoryTools.reader(self)

    def test_number_is_always_offered_and_says_when_the_node_has_no_service(self):
        import httpx as raw
        with service.app.test_request_context():
            self.assertIn('number_details', [t.name for t in self.reader().tools({})])

        def absent(request):
            raise raw.ConnectError('no service', request=request)
        real = reads.httpx.Client
        with patch.object(reads.httpx, 'Client', lambda **kw: real(transport=raw.MockTransport(absent), **kw)), \
                service.app.test_request_context(headers={'Authorization': 'Bearer owner-token'}):
            result = self.reader().number({})
        self.assertEqual(result['state'], 'unavailable')
        self.assertIn('not available on this server', result['recovery'])

    def test_number_reads_with_the_owner_bearer_and_checks_the_answer(self):
        import httpx as raw
        seen = []

        def answer(request):
            seen.append(request)
            return raw.Response(200, json={'number': '58213', 'changes': [
                {'at': 1000, 'old': '61234', 'new': '58213', 'reason': 'Birthday gift'}]})
        real = reads.httpx.Client
        with patch.object(reads.httpx, 'Client', lambda **kw: real(transport=raw.MockTransport(answer), **kw)), \
                service.app.test_request_context(headers={'Authorization': 'Bearer owner-token'}):
            result = self.reader().number({})
        self.assertEqual(seen[0].headers['Authorization'], 'Bearer owner-token')
        self.assertEqual(str(seen[0].url), 'http://node-numbers-admin:8093/people/number')
        self.assertEqual(result['state'], 'ok')
        self.assertEqual(result['number'], '58213')
        self.assertEqual(result['changes'], [{'at': 1000, 'old': '61234', 'new': '58213', 'reason': 'Birthday gift'}])

        def broken(request):
            return raw.Response(200, json={'number': 58213})
        with patch.object(reads.httpx, 'Client', lambda **kw: real(transport=raw.MockTransport(broken), **kw)), \
                service.app.test_request_context(headers={'Authorization': 'Bearer owner-token'}):
            self.assertEqual(self.reader().number({})['state'], 'unavailable')
