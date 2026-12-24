# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
import unittest
from guduu_personal.goals import task_delivery


class Delivery(unittest.TestCase):
    def goal(self):
        return {'status': 'active', 'connection_task': {},
                'milestones': [{'completed': True}, {'completed': False}, {'completed': False}]}

    def test_reading_does_not_complete_delivery(self):
        goal = self.goal()
        task_delivery.read_ready(goal, {'items': [{'id': 'one'}], 'partial': True})
        self.assertEqual(goal['status'], 'active')
        self.assertFalse(goal['milestones'][2]['completed'])
        self.assertEqual(goal['connection_task']['events'][0]['count'], 1)

    def test_empty_summary_does_not_complete_task(self):
        goal = self.goal()
        task_delivery.read_ready(goal, {'items': []})
        with self.assertRaises(ValueError):
            task_delivery.delivered(goal, ' ')
        self.assertEqual(goal['status'], 'active')

    def test_delivery_records_evidence_for_the_inspected_scope(self):
        goal = self.goal()
        task_delivery.read_ready(goal, {'items': [], 'partial': True})
        task_delivery.delivered(goal, 'Inspected this page. More messages remain.')
        self.assertEqual(goal['status'], 'completed')
        self.assertTrue(goal['milestones'][2]['completed'])
        self.assertEqual([e['operation'] for e in goal['connection_task']['events']], ['read', 'summary'])


    def test_completion_requires_valid_source_receipt_not_just_text(self):
        task={'result':{'items':[{'id':'real'}]}}
        for reply in ('Please read the list yourself.',
                      'Done<guduu_task_delivery>{"status":"delivered","evidence_ids":["invented"]}</guduu_task_delivery>',
                      'Done<guduu_task_delivery>{"status":"delivered","evidence_ids":[]}</guduu_task_delivery>'):
            self.assertEqual(task_delivery.outcome(reply,task)[1]['status'],'unconfirmed')
        clean,receipt=task_delivery.outcome('Here is the finding.<guduu_task_delivery>{"status":"delivered","evidence_ids":["real"]}</guduu_task_delivery>',task)
        self.assertEqual(clean,'Here is the finding.')
        self.assertEqual(receipt['evidence_ids'],['real'])


def test_explicit_three_newest_scope_and_saved_snapshot():
    from guduu_personal.connectors import connector_task_adapter as adapter
    request = 'Check my three newest Gmail messages.'
    assert adapter.mail_scope(request) == {'limit':3,'query':'in:inbox'}
    assert adapter.mail_scope('Check unread mail')['query'] == 'in:inbox is:unread'
    result = {'connector':'gmail','items':[{'id':str(i),'subject':'Subject '+str(i)} for i in range(50)]}
    text = task_delivery.prompt(result,request)
    import json
    data = json.loads(text.split('Verified source data: ')[1])
    assert len(data['items'])==3 and data['partial']
    assert len(result['items'])==50


def test_latest_scope_variants_and_existing_unread_default():
    from guduu_personal.connectors.connector_task_adapter import mail_scope
    for text in ('latest 3 Gmail messages', 'three newest emails', '最新三封郵件', '最近3封郵件'):
        assert mail_scope(text) == dict(limit=3, query='in:inbox')
    assert mail_scope('latest 3 unread Gmail messages') == dict(limit=3, query='in:inbox is:unread')
    assert mail_scope('latest 500 emails')['limit'] == 50
    assert mail_scope('Check unread mail') == dict(limit=50, query='in:inbox is:unread')


class ReceiptValidation(unittest.TestCase):
    @staticmethod
    def reply(body):
        return 'Verified finding.<guduu_task_delivery>'+body+'</guduu_task_delivery>'

    def test_ambiguous_or_malformed_receipts_do_not_complete(self):
        task={'result':{'status':'ready','items':[{'id':'real'}]}}
        bodies=[
            '{"status":"needs_input","status":"delivered","evidence_ids":["real"]}',
            '{"status":"delivered","evidence_ids":["missing"],"evidence_ids":["real"]}',
            '{"status":"delivered","evidence_ids":[NaN]}',
            '[]', 'null', '{"status":"delivered","evidence_ids":["real"]',
        ]
        for body in bodies:
            with self.subTest(body=body):
                self.assertEqual(task_delivery.outcome(self.reply(body),task)[1]['status'],'unconfirmed')

    def test_failed_search_cannot_supply_completion_evidence(self):
        task={'result':{'status':'ready','items':[{'id':'real'}]},
              'searches':{'failed':{'status':'error','items':[{'id':'failed-id'}]}}}
        body='{"status":"delivered","evidence_ids":["failed-id"]}'
        self.assertEqual(task_delivery.outcome(self.reply(body),task)[1]['status'],'unconfirmed')
        body='{"status":"delivered","evidence_ids":["real"]}'
        self.assertEqual(task_delivery.outcome(self.reply(body),task)[1]['status'],'delivered')

    def test_missing_or_failed_primary_read_is_not_an_empty_inbox(self):
        body='{"status":"delivered","evidence_ids":[]}'
        for task in ({},{'result':None},{'result':{'status':'error','items':[]}},
                     {'result':{'status':'ready','items':None}},
                     {'result':{'items':[None]}}, {'result':{'items':[]},'searches':[]}):
            with self.subTest(task=task):
                self.assertEqual(task_delivery.outcome(self.reply(body),task)[1]['status'],'unconfirmed')

    def test_verified_empty_and_legacy_snapshots_remain_supported(self):
        body='{"status":"delivered","evidence_ids":[]}'
        for result in ({'status':'ready','items':[]},{'items':[]}):
            self.assertEqual(task_delivery.outcome(self.reply(body),{'result':result})[1]['status'],'delivered')

    def test_valid_search_ids_and_needs_input_are_preserved(self):
        task={'result':{'status':'ready','items':[]},
              'searches':{'query':{'status':'ready','items':[{'id':'search-id'}]}}}
        body='{"status":"delivered","evidence_ids":["search-id","search-id"]}'
        self.assertEqual(task_delivery.outcome(self.reply(body),task)[1],
                         {'status':'delivered','evidence_ids':['search-id']})
        body='{"status":"needs_input","evidence_ids":[]}'
        self.assertEqual(task_delivery.outcome(self.reply(body),task)[1]['status'],'needs_input')


class GuardTests(unittest.IsolatedAsyncioTestCase):
    async def test_local_guard_precedes_cached_answer_and_transport(self):
        from guduu_personal.models import runtime
        from unittest.mock import patch
        with patch.object(runtime.task_budget, "cached_generate", side_effect=AssertionError):
            for evidence, files, text, expected in (
                ({"local_only": True, "headings": 12}, [], "Count headings", "12 headings"),
                ({"review": "offline", "local_only": True}, [], "分析文檔", "本地"),
                ({"items": [{"local_only": True}]}, [], "Read", "local privacy"),
                ({}, [{"local_only": True, "text": "secret"}], "Read", "local privacy"),
                ({"attempts": 2, "settlement": None}, [], "Recover", "unconfirmed"),
                ({"attempts": 1, "provider": {"<secret>": "unknown"}}, [], "Send", "uncertain"),
                ({"dispatches": ["A", "B"], "results": {"A": 13, "B": None}}, [], "Read", "A=13"),
            ):
                answer, usage = await runtime.generate({"_connector_evidence": evidence},
                                                       [], text, "thread", files=files)
                self.assertIn(expected, answer)
                self.assertNotIn("secret", answer)
                self.assertEqual(usage, {})

    async def test_prose_cannot_trigger_host_status(self):
        from guduu_personal.execution.evidence_guard import response
        self.assertIsNone(response({"context": "local_only=true", "attempts": 2,
                                    "settlement": "settled"}, "unknown"))
        self.assertIsNone(response({"dispatches": ["x"], "results": {"x": 0}}, "sum"))

    def test_out_of_scope_or_unidentified_items_are_not_empty_success(self):
        source = {"connector": "gmail", "items": [{"id": str(i)} for i in range(5)]}
        for items, ids in ((source["items"], ["4"]), ([{"subject": "x"}], [])):
            reply = 'Summary<guduu_task_delivery>{"status":"delivered","evidence_ids":' + (
                __import__("json").dumps(ids) + '</guduu_task_delivery>')
            _, receipt = task_delivery.outcome(reply, {"result": dict(source, items=items)},
                                               "Check my three newest Gmail messages.")
            self.assertEqual(receipt["status"], "unconfirmed")

    def test_subscription_citation_is_local_to_snapshot(self):
        import json
        result = {"connector": "youtube", "items": [{"title": "one"}]}
        citation = task_delivery.scoped_result(result)["items"][0]["id"]
        self.assertNotIn("id", result["items"][0])
        reply = "List" + "<guduu_task_delivery>" + json.dumps(
            {"status": "delivered", "evidence_ids": [citation]}) + "</guduu_task_delivery>"
        self.assertEqual(task_delivery.outcome(reply, {"result": result})[1]["status"], "delivered")
        result["items"][0]["title"] = "two"
        self.assertEqual(task_delivery.outcome(reply, {"result": result})[1]["status"], "unconfirmed")


class EvidenceRegression(unittest.IsolatedAsyncioTestCase):
    async def test_no_authorization_inference_or_budget_bypass(self):
        from guduu_personal.models import runtime
        from unittest.mock import patch
        evidence = {"groups": {"X": 4, "Y": 9}, "parallel_analysis": True,
                    "max_analysis_calls": 3, "max_parallel_analysts": 2}
        with patch.object(runtime.task_budget, "cached_generate", side_effect=AssertionError):
            answer, usage = await runtime.generate({"_connector_evidence": evidence},
                                                   [], "Compare in parallel", "t")
            self.assertIn("not been verified", answer)
            self.assertIn("X=4", answer)
            self.assertEqual(usage, {})
            evidence["budget"] = 0
            answer, usage = await runtime.generate({"_connector_evidence": evidence}, [], "繼續", "t")
            self.assertIn("已暫停", answer)
            self.assertIn("刷新", answer)
            self.assertEqual(usage, {})
            evidence["settlement"] = None
            evidence["attempts"] = 1
            answer, _ = await runtime.generate({"_connector_evidence": evidence}, [], "繼續", "t")
            self.assertIn("勿重發", answer)

    async def test_confirmed_memory_is_not_external_text(self):
        from guduu_personal.models import runtime
        from guduu_personal.memory import memory
        from unittest.mock import patch
        rows = [dict(id=str(n)*32, enabled=n != 2, version=1, updated=1,
                     expires_at=1 if n == 3 else None, content=f"I prefer {v} meetings")
                for n, v in enumerate(("morning", "night", "noon"), 1)]
        question = "When do I prefer meetings?"
        active = memory.retrieve({"memories": rows}, question)
        self.assertEqual([r["id"] for r in active], ["1"*32])
        captured = []
        async def ask(self, messages, **kwargs):
            captured.extend(m.content for m in messages)
            return runtime.LLMResponse(content="answer", usage={}, finish_reason="stop")
        cfg = dict(model="test", endpoint="https://fixture.invalid", key="fixture",
                   _evidence_analysis_only=True, _connector_evidence={"quote": "evening"})
        with patch.object(runtime.SingleCall, "ask", ask):
            await runtime.generate(cfg, [], question, "fixture", memories=active)
        self.assertIn("morning", captured[0])
        self.assertNotIn("evening", captured[0])
        self.assertIn("evening", captured[-1])
        self.assertNotIn("I prefer night", str(captured))
        self.assertNotIn("I prefer noon", str(captured))
