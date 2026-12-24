# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
import unittest
from types import SimpleNamespace
from unittest.mock import Mock,patch
from guduu_personal.execution import action_protocol as protocol
import test_sessions as fixture
from guduu_personal.execution import chat_dispatch


class Protocol(unittest.TestCase):
    def setUp(self):
        self.events=[];self.token=protocol._observer.set(self.events.append)
        self.host=SimpleNamespace(identify=lambda:'owner',Rejected=fixture.service.Rejected)
    def tearDown(self):protocol._observer.reset(self.token)

    def test_owner_and_envelope_reject_before_handler(self):
        handler=Mock()
        for actor,body in [('foreign',{'action':'gmail_send','revision':'r'}),('owner',{'action':'unknown','revision':'r'}),('owner',{'action':'gmail_send'})]:
            with self.subTest(actor=actor,body=body),self.assertRaises(fixture.service.Rejected):protocol.invoke(self.host,actor,body,handler)
        handler.assert_not_called()

    def test_uncertain_receipt_is_not_relabelled_or_retried(self):
        result={'email_draft':{'state':'uncertain','message_id':'fixture'}};handler=Mock(return_value=result)
        self.assertIs(protocol.invoke(self.host,'owner',{'action':'gmail_send','revision':'r'},handler),result)
        handler.assert_called_once();self.assertEqual(self.events[0]['outcome'],'returned')
        self.assertNotIn('completed',self.events[0]);self.assertEqual(self.events[0]['automatic_retries'],0)

    def test_failure_and_observer_never_repeat_dispatch(self):
        handler=Mock(side_effect=TimeoutError('private'))
        with self.assertRaises(TimeoutError):protocol.invoke(self.host,'owner',{'action':'gmail_send','revision':'r'},handler)
        handler.assert_called_once();self.assertNotIn('private',str(self.events));self.assertEqual(self.events[0]['outcome'],'raised')
        token=protocol._observer.set(Mock(side_effect=OSError()))
        try:self.assertEqual(protocol.invoke(self.host,'owner',{'action':'gmail_check','revision':'r'},lambda *a:{'ok':True}),{'ok':True})
        finally:protocol._observer.reset(token)

    def test_memory_reuses_exact_transaction_and_capacity_policy(self):
        transaction=object();account={'revision':'r'};capacity=lambda:123;handler=Mock(return_value={'revision':'next'})
        body={'action':'memory_save','revision':'r'}
        protocol.invoke(self.host,'owner',body,handler,transaction=transaction,account=account,capacity=capacity)
        handler.assert_called_once_with(self.host,transaction,'owner',account,body,capacity=capacity)
        with self.assertRaises(fixture.service.Rejected):protocol.invoke(self.host,'owner',body,handler)

    def test_legacy_memory_handler_gets_no_new_capacity_keyword(self):
        received=[]
        def old(service,c,actor,account,body):received.append(actor);return {'revision':'next'}
        protocol.invoke(self.host,'owner',{'action':'memory_save','revision':'r'},old,transaction=object(),account={})
        self.assertEqual(received,['owner'])

    def test_binding_changed_after_handler_hides_response_without_retry(self):
        self.host.identify=Mock(side_effect=['owner','foreign']);handler=Mock(return_value={'private':'result'})
        with self.assertRaises(fixture.service.Rejected):protocol.invoke(self.host,'owner',{'action':'gmail_check','revision':'r'},handler)
        handler.assert_called_once()

    def test_routes_cannot_invent_modules_or_switch_action(self):
        with patch.object(protocol,'import_module') as load:
            for action in ('app.write','__import__',[],None):self.assertIsNone(protocol.resolve(action))
            load.assert_not_called()
        handler=Mock()
        with patch.object(protocol,'import_module',return_value=SimpleNamespace(handle=handler)):
            resolved=protocol.resolve('gmail_check')
            with self.assertRaises(fixture.service.Rejected):resolved(self.host,'owner',{'action':'gmail_send','revision':'r'})
        handler.assert_not_called()

    def test_feature_routes_and_catalog_match(self):
        for action,target in protocol.ROUTES.items():
            if action not in protocol.MEMORY and not action.startswith('gmail_'):
                self.assertEqual(chat_dispatch.FEATURE_ACTIONS[action],target)
        rows=protocol.catalog();self.assertEqual(len(rows),len({v['id'] for v in rows}))
        self.assertTrue(all({'input','output','authority','cost','confirmation','cancellation','timeout','recovery'}<=set(v) for v in rows))
        from guduu_personal.catalog.personal_tools import build
        tool=next(t for t in build({'capabilities':{'items':[{'id':'gmail.send','actions':['gmail_send'],'state':'permission_required'}]}}) if t.name=='capability_details')
        result=tool.handler({'id':'gmail.send'})['item']
        self.assertEqual(result['state'],'permission_required');self.assertEqual(result['operation_contracts'][0]['id'],'gmail_send')
