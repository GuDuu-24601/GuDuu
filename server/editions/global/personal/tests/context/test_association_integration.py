# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Actual authenticated chat handler with synthetic answer/judgment providers."""
import json
from unittest.mock import patch
import unittest
import test_sessions as fixture
service=fixture.service
from guduu_personal.context import conversation_associations as assoc
from guduu_personal.goals import goal_followup

class AssociationIntegration(unittest.TestCase):
    call=fixture.Sessions.call
    state=fixture.Sessions.state
    post=fixture.Sessions.post
    def setUp(self):
        fixture.Sessions.setUp(self)
        with service.database() as c:
            for table in ('personal_associations','personal_ideas'):c.execute('DELETE FROM '+table)
        self.state()
        with service.database() as c:
            a=service.account(c,'one');a['memories']=[dict(id='project',content='Telecom project',enabled=True,version=1,created=10,updated=10,source_turn='old')];service.save(c,'one',a)
            c.execute('INSERT INTO turns VALUES(?,?,?,?,?,?)',('one','old','past','succeeded',10,service.seal('one','old',dict(text='I am working on the telecom project',reply='old reply',model='test'))))
    def send_answer(self,text,relation,turn='b',mutation=None,goal=None):
        state=self.state();seen=[]
        async def generate(*args,**kwargs):
            seen.append(kwargs['cooperation_prompt'])
            if mutation:
                with service.database() as c:mutation(c)
            source='memory:project' if not goal else 'goal:'+goal['id']
            value=dict(source=source,relation=relation,evidence=text) if relation else None
            return 'Explain first; ask only when related.'+assoc.OPEN+json.dumps(value)+assoc.CLOSE,{}
        choice=dict(intent='reply',task_type='general',difficulty='standard')
        if goal:choice['goal']=goal['decision']
        with patch.object(service,'generate',generate),patch.object(service.conversation_judgment,'choose',return_value=choice):
            result=self.call(dict(action='send',revision=state['revision'],thread=state['thread'],id=turn*32,text=text,consent=True))
        self.assertEqual(result.status_code,200)
        return next(v for v in self.state()['turns'] if v['id']==turn*32),seen
    def test_private_reply_has_source_and_no_metadata_leak_then_confirm(self):
        first,seen=self.send_answer('What is this about?','possible')
        self.assertIn('I am working on the telecom project',seen[0])
        self.assertNotIn(assoc.OPEN,first['reply'])
        self.assertEqual(first['association_receipt']['relation'],'possible')
        second,_=self.send_answer('Yes, that is the same project','confirmed','c')
        self.assertEqual(second['association_receipt']['relation'],'confirmed')
        self.assertIsNone(second['goal_receipt'])
        self.assertEqual(len(self.state()['memories']),1)
    def test_rejected_match_not_sent_to_next_answer(self):
        self.send_answer('What is this?','possible')
        second,_=self.send_answer('No, a different project','rejected','c')
        self.assertEqual(second['association_receipt']['relation'],'rejected')
        third,seen=self.send_answer('Tell me more',None,'d')
        self.assertNotIn('PRIVATE ASSOCIATION CANDIDATES',seen[0])
        self.assertIsNone(third['association_receipt'])
    def test_forgetting_while_answer_runs_discards_stale_source_reply(self):
        def forget(c):
            a=service.account(c,'one');a['memories']=[];service.save(c,'one',a)
        row,_=self.send_answer('What is this?','possible',mutation=forget)
        self.assertEqual(row['status'],'discarded');self.assertIsNone(row['reply'])
        with service.database() as c:self.assertEqual(c.execute('SELECT count(*) FROM personal_associations').fetchone()[0],0)
    def test_revoked_source_still_discards_budget_fallback_after_generation_raises(self):
        self.check_budget_revocation(forget=True)

    def test_removed_turn_invalidates_budget_fallback_even_with_current_memory(self):
        self.check_budget_revocation(forget=False)

    def check_budget_revocation(self, *, forget):
        state = self.state()
        async def generate(*args, **kwargs):
            with service.database() as c:
                if forget:
                    account = service.account(c, 'one')
                    account['memories'] = []
                    service.save(c, 'one', account)
                else:
                    c.execute("DELETE FROM turns WHERE actor='one' AND id='old'")
            raise service.model_access.UsageError('TASK_CONTEXT_BUDGET_REQUIRED')
        choice = dict(intent='reply', task_type='general', difficulty='standard')
        with patch.object(service, 'generate', generate), \
                patch.object(service.conversation_judgment, 'choose', return_value=choice), \
                patch.object(service.memory_views, 'current_references', wraps=service.memory_views.current_references) as refs, \
                patch.object(service.context_delivery, 'check', wraps=service.context_delivery.check) as delivery:
            result = self.call(dict(action='send', revision=state['revision'],
                                    thread=state['thread'], id='e' * 32,
                                    text='What is the telecom project about?', consent=True))
        self.assertEqual(result.status_code, 200)
        self.assertTrue(refs.called)
        self.assertIn('project', [r['id'] for r in refs.call_args.args[1]])
        if forget:
            self.assertFalse(delivery.called)
        else:
            self.assertTrue(delivery.called)
            self.assertTrue(any(row['id'] == 'memory:project' for row in delivery.call_args.args[4]))
        row = next(row for row in self.state()['turns'] if row['id'] == 'e' * 32)
        self.assertEqual(row['status'], 'discarded')
        self.assertIsNone(row['reply'])

    def test_confirmed_goal_link_reuses_goal_in_same_transaction(self):
        state=self.state()
        create=dict(action='create',id='',revision='',title='Telecom rollout',evidence='Roll out telecom',next_step='',completion_criteria='Delivered',steps=[dict(title='Review rollout',criteria='Reviewed',owner='user',depends_on=[])])
        with service.database() as c:
            ident=goal_followup.apply(service,c,'one','past','goal-turn','Roll out telecom',create,now=100)
            a=service.account(c,'one');candidates=assoc.build(service,c,'one',a,state['thread'],'Telecom')
            candidate=next(v for v in candidates if v['id']=='goal:'+ident)
            assoc.commit(service,c,'one',a,state['thread'],'suggest',dict(source=candidate['id'],revision=candidate['revision'],relation='possible',evidence='Telecom'),candidates)
        row,_=self.send_answer('Yes, roll out telecom','confirmed',goal={'id':ident,'decision':{**create,'title':'Duplicate rollout','evidence':'Yes, roll out telecom'}})
        self.assertEqual(row['goal_receipt'],ident)
        with service.database() as c:
            self.assertEqual(c.execute('SELECT count(*) FROM personal_ideas WHERE actor=?',('one',)).fetchone()[0],1)
            candidates=assoc.build(service,c,'one',service.account(c,'one'),state['thread'],'Telecom')
            self.assertEqual(next(v for v in candidates if v['id']=='goal:'+ident)['relation'],'confirmed')
