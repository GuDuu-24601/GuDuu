# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Response-only regressions. No account, network, model or quota is used."""
import json
import unittest
import httpx
from guduu_personal.goals.private_task_routing import decode_route, RouteFailure

class DestinationResponseTests(unittest.TestCase):
    def response(self,content,finish='stop'):
        return httpx.Response(200,json={'choices':[{'finish_reason':finish,'message':{'content':content}}]})
    def value(self):
        return {'kind':'new','room':None,'name':'入門活動','reason':'這是獨立的新任務。','text':'準備活動方案。'}
    def test_plain_and_fenced_json_have_same_meaning(self):
        raw=json.dumps(self.value(),ensure_ascii=False)
        for text in (raw,'```json\n'+raw+'\n```','```\n'+raw+'\n```'):
            result=decode_route(self.response(text),[])
            self.assertEqual(result['kind'],'new');self.assertEqual(result['text'],'準備活動方案。')
    def test_no_action_from_truncated_or_embedded_prose(self):
        raw=json.dumps(self.value())
        for content,finish in ((raw,'length'),('Here is the result: '+raw,'stop'),('```json\n'+raw,'stop')):
            with self.assertRaises(RouteFailure):decode_route(self.response(content,finish),[])
    def test_duplicate_and_unverified_room_rejected(self):
        raw=json.dumps(self.value()).replace('"kind": "new"','"kind":"new","kind":"existing"')
        with self.assertRaises(RouteFailure):decode_route(self.response(raw),[])
        value=self.value();value.update(kind='existing',room='!other:test')
        with self.assertRaises(RouteFailure):decode_route(self.response(json.dumps(value)),[])
    def test_valid_existing_still_requires_verified_candidate(self):
        value=self.value();value.update(kind='existing',room='!own:test')
        result=decode_route(self.response(json.dumps(value)),[{'room':'!own:test','name':'已核對頻道'}])
        self.assertEqual(result['name'],'已核對頻道')


class FocusedBudgetTests(unittest.TestCase):
    def test_ledger_scope_ignores_other_owner_thread_and_unconfirmed_links(self):
        import sqlite3
        from types import SimpleNamespace
        from contextlib import nullcontext
        from guduu_personal.goals.private_task_routing import focused_budget
        db=sqlite3.connect(':memory:');db.row_factory=sqlite3.Row
        db.execute('CREATE TABLE turns(actor,thread,id,created,document)')
        for actor,thread,identity,created,state in [('owner','thread','old',1,'linked'),('other','thread','other-owner',5,'linked'),('owner','other','other-thread',6,'linked'),('owner','thread','pending',7,'submitted')]:
            db.execute('INSERT INTO turns VALUES(?,?,?,?,?)',(actor,thread,identity,created,json.dumps({'text':'budget 999999','task_link':{'room':'room','event':'event','state':state}})))
        calls=[]
        def status(owner,identity):
            calls.append((owner,identity))
            return dict(limit=5571.32,spent=4640.33,held=0,remaining=930.99,state='open',private='must not enter prompt')
        app=SimpleNamespace(ROOT=None,database=lambda:nullcontext(db),unseal=lambda a,i,d:json.loads(d),free_allowance=SimpleNamespace(is_free=lambda *a:False,primary_budget=lambda *a:True),stripe_billing=SimpleNamespace(store=lambda _:SimpleNamespace(task_status=status)))
        result=focused_budget(app,'owner','thread','room')
        self.assertEqual(result,dict(limit=5571.32,spent=4640.33,held=0,remaining=930.99,state='open'))
        self.assertEqual(calls,[('owner','old')])
        self.assertIsNone(focused_budget(app,'owner','thread','another-room'))
        self.assertIsNone(focused_budget(app,'owner','thread',None))
        self.assertEqual(calls,[('owner','old')]);db.close()

    def test_cancelled_ledger_state_is_preserved_without_mutation(self):
        import sqlite3
        from types import SimpleNamespace
        from contextlib import nullcontext
        from guduu_personal.goals.private_task_routing import focused_budget
        db=sqlite3.connect(':memory:');db.row_factory=sqlite3.Row
        db.execute('CREATE TABLE turns(actor,thread,id,created,document)')
        db.execute('INSERT INTO turns VALUES(?,?,?,?,?)',('owner','thread','parent',1,json.dumps({'task_link':{'room':'room','event':'event','state':'linked'}})))
        status=dict(limit=5000,spent=3000,held=0,remaining=2000,state='cancelled')
        app=SimpleNamespace(ROOT=None,database=lambda:nullcontext(db),unseal=lambda a,i,d:json.loads(d),free_allowance=SimpleNamespace(is_free=lambda *a:False,primary_budget=lambda *a:True),stripe_billing=SimpleNamespace(store=lambda _:SimpleNamespace(task_status=lambda *a:status)))
        self.assertEqual(focused_budget(app,'owner','thread','room')['state'],'cancelled')
        self.assertEqual(status['state'],'cancelled');db.close()


class RouteContractTests(unittest.TestCase):
    def test_route_emits_system_user_budget_contract(self):
        # The gateway implementation now belongs to Cloud. Check the producer's
        # actual payload here; Cloud tests exercise its actual role validator.
        from types import SimpleNamespace
        from unittest.mock import patch
        from guduu_personal.goals.private_task_routing import select_route
        funding = dict(limit=11147.53, spent=6000, held=0, remaining=5147.53, state='open')
        app = SimpleNamespace(model_settings=lambda *a, **kw: {'model': 'fixture'},
                              conversation_judgment=SimpleNamespace(context=lambda history: history))
        def post(client, settings, **payload):
            self.assertEqual([row['role'] for row in payload['messages']], ['system', 'user'])
            self.assertIn('server_budget: ' + json.dumps(funding, ensure_ascii=False),
                          payload['messages'][0]['content'])
            reply = dict(kind='existing', room='!task:test', name='task', reason='same task',
                         text='continue', followup=True)
            return httpx.Response(200, json={'choices': [{'finish_reason': 'stop',
                'message': {'content': json.dumps(reply)}}]})
        with patch('guduu_personal.goals.private_task_routing.focused_budget', return_value=funding), \
                patch('guduu_personal.goals.private_task_routing.usage_transport.post', side_effect=post) as send:
            result = select_route(app, 'owner', {'thread': 'thread'}, 'continue', [], 'request',
                                  [dict(room='!task:test', name='task')], '!task:test')
        self.assertTrue(result['followup'])
        send.assert_called_once()
