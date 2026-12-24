# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
import copy,json
from types import SimpleNamespace
from unittest.mock import Mock,patch
from test_reply_revision_generate import RevisionGenerationTests,Rejected
from guduu_personal.billing.subscriptions import UsageError
from guduu_personal.context import reply_revision_generate as generation
from guduu_personal.context import revision_budget
QUOTE=dict(id='b'*32,revision='c'*32,expiresAt=9999999999999,title='Task',minimum=0,maximum=300,available=1000,periodLimit=7000,spent=2,approved=0,additional=False)
class RevisionBudgetTests(RevisionGenerationTests):
 def test_old_receipt_cannot_authorize_a_different_current_quote(self):
  result=self.paused();body=self.confirmation(result)
  body['quote_id']='e'*32;body['quote_revision']='f'*32
  # An idempotent ledger receipt for an earlier quote must not authorize this checkpoint.
  self.store.confirm.return_value=None
  with self.assertRaises(Rejected):revision_budget.handle(self.app,'requester',body)
  self.store.confirm.assert_not_called()
 def setUp(self):
  super().setUp();self.body.update(action='task_agent_generate',kind='task')
  self.store=Mock();self.store.quote.return_value=copy.deepcopy(QUOTE)
  self.app.ROOT='private';self.app.stripe_billing=SimpleNamespace(store=Mock(return_value=self.store))
  self.budget_auth=patch.object(revision_budget,'authorize',return_value='scope').start();self.ok=self.provider.side_effect
 def paused(self):
  self.provider.side_effect=UsageError('TASK_BUDGET_CONFIRMATION_REQUIRED')
  result=generation.generate(self.app,'requester',self.body,namespace='task-agent')['revision_generation']
  self.assertEqual(result['state'],'budget_paused');self.assertEqual(result['billing'],'not_sent');return result
 def confirmation(self,result):
  return dict(action='task_agent_budget',operation='confirm',generation=result['budget']['generation'],quote_id=QUOTE['id'],quote_revision=QUOTE['revision'])
 def test_unsent_requires_confirmation_and_runs_once(self):
  result=self.paused()
  self.assertEqual(generation.generate(self.app,'requester',self.body,namespace='task-agent')['revision_generation'],result)
  self.assertEqual(self.provider.call_count,1);self.store.quote.return_value=None
  revision_budget.handle(self.app,'requester',self.confirmation(result));self.provider.side_effect=self.ok
  final=generation.generate(self.app,'requester',self.body,namespace='task-agent')
  self.assertEqual(final['revision_generation']['state'],'succeeded')
  self.assertEqual(final,generation.generate(self.app,'requester',self.body,namespace='task-agent'));self.assertEqual(self.provider.call_count,2)
  with self.assertRaises(Rejected):revision_budget.handle(self.app,'requester',self.confirmation(result))
  self.assertEqual(self.provider.call_count,2)
 def test_dispatched_failure_never_resumes(self):
  def sent(*a,**k):
   self.meter.dispatched=True;raise UsageError('TASK_BUDGET_CONFIRMATION_REQUIRED')
  self.provider.side_effect=sent
  result=generation.generate(self.app,'requester',self.body,namespace='task-agent')['revision_generation']
  self.assertEqual(result['state'],'uncertain');self.assertNotIn('budget',result)
  generation.generate(self.app,'requester',self.body,namespace='task-agent')
  self.assertEqual(self.provider.call_count,1);self.store.quote.assert_not_called()
 def test_owner_settings_scope_reject_before_approval(self):
  result=self.paused();body=self.confirmation(result)
  with self.assertRaises(Rejected):revision_budget.handle(self.app,'other',body)
  self.app.binding=lambda a:'changed'
  with self.assertRaises(Rejected):revision_budget.handle(self.app,'requester',body)
  self.app.binding=lambda a:'settings';self.budget_auth.return_value='new-scope'
  with self.assertRaises(Rejected):revision_budget.handle(self.app,'requester',body)
  self.store.confirm.assert_not_called()
 def test_expired_quote_does_not_authorize_resume(self):
  result=self.paused();self.store.confirm.side_effect=UsageError('TASK_QUOTE_EXPIRED')
  with self.assertRaises(Rejected):revision_budget.handle(self.app,'requester',self.confirmation(result))
  generation.generate(self.app,'requester',self.body,namespace='task-agent');self.assertEqual(self.provider.call_count,1)
 def test_status_refresh_never_infer_or_approve(self):
  result=self.paused()
  for op in ('status','refresh'):revision_budget.handle(self.app,'requester',dict(action='task_agent_budget',operation=op,generation=result['budget']['generation']))
  self.assertEqual(self.provider.call_count,1);self.store.confirm.assert_not_called()
 def test_paid_selection_cached_on_resume(self):
  self.body['prompt']=json.dumps(dict(latest='task',history=[]));selection=SimpleNamespace(dispatched=False)
  self.app.model_settings.side_effect=lambda *a,**k:dict(_meter=selection if k['purpose']=='skill_selection' else self.meter,model='personal-main-model')
  def choose(*a,**k):
   selection.dispatched=True;k['observe_usage']({'prompt_tokens':5,'completion_tokens':2,'total_tokens':7});return {'kind':'task'}
  with patch('guduu_personal.context.conversation_judgment.choose',side_effect=choose) as select,patch('task_routing.use_judgment'),patch('task_routing.reset_judgment'):
   self.provider.side_effect=UsageError('TASK_BUDGET_CONFIRMATION_REQUIRED')
   result=generation.generate(self.app,'requester',self.body,namespace='task-agent',semantic=True)['revision_generation']
   self.assertEqual(result['state'],'budget_paused');self.assertEqual(result['billing'],'reported');self.store.quote.return_value=None
   revision_budget.handle(self.app,'requester',self.confirmation(result));self.provider.side_effect=self.ok
   final=generation.generate(self.app,'requester',self.body,namespace='task-agent',semantic=True)['revision_generation']
   self.assertEqual(final['state'],'succeeded');self.assertEqual(select.call_count,1);self.assertEqual(final['usage']['total_tokens'],37)

 def test_changed_prompt_after_confirmation_never_dispatches(self):
  result=self.paused();self.store.quote.return_value=None
  revision_budget.handle(self.app,'requester',self.confirmation(result))
  with self.assertRaises(Rejected):generation.generate(self.app,'requester',dict(self.body,prompt='changed'),namespace='task-agent')
  self.assertEqual(self.provider.call_count,1)

 def test_planning_generation_requires_explicit_confirmation_too(self):
  self.body['action']='task_conversation_generate';self.provider.side_effect=UsageError('TASK_BUDGET_CONFIRMATION_REQUIRED')
  result=generation.generate(self.app,'requester',self.body,namespace='task-conversation')['revision_generation']
  self.assertEqual(result['state'],'budget_paused');self.store.quote.return_value=None
  revision_budget.handle(self.app,'requester',self.confirmation(result));self.provider.side_effect=self.ok
  final=generation.generate(self.app,'requester',self.body,namespace='task-conversation')['revision_generation']
  self.assertEqual(final['state'],'succeeded')
  generation.generate(self.app,'requester',self.body,namespace='task-conversation');self.assertEqual(self.provider.call_count,2)
