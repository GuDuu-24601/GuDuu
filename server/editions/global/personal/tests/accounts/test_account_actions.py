# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Owner isolation and transaction rollback at the extracted write boundary."""
import time
import unittest
from unittest.mock import patch
import test_sessions as fixture
from guduu_personal.accounts import account_actions
from guduu_personal.execution import error_contract
service=fixture.service

class AccountActions(unittest.TestCase):
    call=fixture.Sessions.call
    state=fixture.Sessions.state
    def setUp(self):
        fixture.Sessions.setUp(self)
        self.state();self.state('two')
    def pending(self,actor):
        with service.database() as c:
            a=service.account(c,actor)
            c.execute('INSERT INTO turns VALUES(?,?,?,?,?,?)',(actor,'e'*32,a['thread'],'pending',time.time(),service.seal(actor,'e'*32,dict(text='pending',model='fixture',attachments=[]))))
    def test_stale_and_wrong_origin_do_not_enter_write_handler(self):
        with patch.object(account_actions,'handle') as handle:
            self.assertEqual(self.call(dict(action='name',revision='old',name='New')).status_code,409)
            with service.app.test_client() as client:
                self.assertEqual(client.post('/personal-ai/api/v1/chat',json=dict(action='name',revision='',name='New'),headers={'Origin':'https://foreign.invalid'}).status_code,403)
            handle.assert_not_called()
    def test_name_is_normalized_and_does_not_change_another_owner(self):
        state=self.state();other=self.state('two')
        result=self.call(dict(action='name',revision=state['revision'],name=' Cafe\u0301 '))
        self.assertEqual(result.status_code,200)
        self.assertEqual(result.get_json()['settings']['name'],'Café')
        self.assertEqual(self.state('two')['revision'],other['revision'])
    def test_pending_name_is_rejected_without_mutation(self):
        state=self.state();self.pending('one')
        result=self.call(dict(action='name',revision=state['revision'],name='New'))
        self.assertEqual(result.status_code,409)
        self.assertEqual(self.state()['revision'],state['revision'])
    def test_rules_invalidate_only_owners_pending_turn_and_rollback_on_readback_error(self):
        state=self.state();self.pending('one');self.pending('two')
        body=dict(action='rules_save',revision=state['revision'],enabled=True,text='Use concise replies')
        with patch.object(service,'snapshot',side_effect=RuntimeError('fixture')):
            self.assertEqual(self.call(body).status_code,503)
        with service.database() as c:
            self.assertEqual(service.account(c,'one')['revision'],state['revision'])
            self.assertEqual([r['status'] for r in c.execute('SELECT status FROM turns')],['pending','pending'])
        self.assertEqual(self.call(body).status_code,200)
        with service.database() as c:
            self.assertEqual({r['actor']:r['status'] for r in c.execute('SELECT actor,status FROM turns')},{'one':'discarded','two':'pending'})
    def test_ai_data_agreement_over_http_is_owner_bound_and_withdrawal_stops_main_ai(self):
        state=self.state();notice=state['ai_data_notice']
        self.assertFalse(notice['accepted'])
        consent=lambda accepted,revision:self.call(dict(action='ai_data_consent',revision=revision,accepted=accepted,policy_version=notice['policy_version']))
        self.assertEqual(consent(True,'old').status_code,409)
        state=consent(True,state['revision']).get_json()
        self.assertTrue(state['ai_data_notice']['accepted'] and state['settings']['enabled'])
        self.assertFalse(self.state('two')['ai_data_notice']['accepted'])
        self.pending('one');self.pending('two')
        state=consent(False,state['revision']).get_json()
        self.assertFalse(state['ai_data_notice']['accepted'] or state['settings']['enabled'] or state['can_send'])
        with service.database() as c:
            self.assertEqual({r['actor']:r['status'] for r in c.execute('SELECT actor,status FROM turns')},{'one':'discarded','two':'pending'})
        turned_on=self.call(dict(action='settings',revision=state['revision'],enabled=True,source='platform'))
        self.assertEqual(turned_on.status_code,409)
        self.assertTrue(consent(True,state['revision']).get_json()['settings']['enabled'])
    def test_unchanged_rules_do_not_bump_revision(self):
        state=self.state()
        body=dict(action='rules_save',revision=state['revision'],enabled=False,text='')
        self.assertEqual(self.call(body).get_json()['revision'],state['revision'])
    def test_error_keys_are_opt_in_and_preserve_legacy_code(self):
        for value in (None,'keys-v1','unknown'):
            headers={'Origin':'https://test.invalid','Test-Actor':'one'}
            if value:headers['X-GuDuu-Error-Format']=value
            with service.app.test_client() as client:
                result=client.post('/personal-ai/api/v1/chat',json={'action':'name'},headers=headers)
            self.assertEqual(result.status_code,400)
            self.assertEqual(result.get_json(),error_contract.payload('INVALID_REQUEST',value=='keys-v1'))
        self.assertEqual(error_contract.payload('FUTURE_ERROR',True),{'error':'FUTURE_ERROR'})
    def test_exception_body_does_not_leak_diagnostics(self):
        with service.app.test_request_context(headers={'X-GuDuu-Error-Format':'keys-v1'}):
            response,status=service.failure(RuntimeError('private fixture secret'))
            self.assertEqual(status,503)
            self.assertEqual(response.get_json(),{'error':'SERVICE_UNAVAILABLE','error_key':'service.unavailable','error_format':'keys-v1'})

    def test_outbox_scan_uses_read_snapshot_during_writer(self):
        from guduu_personal.goals import goal_notifications
        with service.database() as writer:
            writer.execute('UPDATE accounts SET document=document WHERE actor=?',('one',))
            with patch.object(service,'database',wraps=service.database) as opened:
                rows=goal_notifications.pending_rows(service,0)
                self.assertEqual(rows,[])
                opened.assert_called_once_with(readonly=True)
