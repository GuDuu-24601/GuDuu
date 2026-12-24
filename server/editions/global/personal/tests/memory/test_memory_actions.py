# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Authenticated memory write boundary after route extraction; fixtures only."""
import unittest
from unittest.mock import patch
import test_sessions as fixture
from guduu_personal.memory import memory_actions
service=fixture.service

class MemoryActions(unittest.TestCase):
    call=fixture.Sessions.call
    state=fixture.Sessions.state
    def setUp(self):
        fixture.Sessions.setUp(self)
        self.state();self.state('two')
    def capacity_override(self, callback):
        original=memory_actions.handle
        def invoke(*args,**kwargs):
            kwargs['capacity']=callback
            return original(*args,**kwargs)
        return patch.object(memory_actions,'handle',side_effect=invoke)
    def seed(self):
        with service.database() as c:
            a=service.account(c,'one')
            a['memory_suggestions']=[dict(id='a'*32,content='Prefers tea',turn='source')]
            service.save(c,'one',a)
        return self.state()
    def accept(self,state,**extra):
        return self.call(dict(action='memory_accept',revision=state['revision'],id='a'*32,content='Prefers tea',enabled=True,expires_at=None,pinned=False,replaces=[],keep_both=False,**extra))
    def test_suggestion_requires_explicit_accept_and_preserves_source(self):
        state=self.seed();self.assertEqual(state.get('memories',[]),[])
        result=self.accept(state);self.assertEqual(result.status_code,200)
        state=result.get_json();self.assertEqual(state['memory_suggestions'],[])
        self.assertEqual(state['memories'][0]['content'],'Prefers tea')
        with service.database() as c:
            saved=service.account(c,'one')['memories'][0]
            self.assertEqual(saved['source'],'confirmed_suggestion')
        self.assertEqual(self.state('two').get('memories',[]),[])
    def test_stale_and_injected_requests_do_not_enter_handler(self):
        state=self.seed()
        with patch.object(memory_actions,'handle',wraps=memory_actions.handle) as handle:
            result=self.accept(dict(state,revision='stale'));self.assertEqual(result.status_code,409)
            handle.assert_not_called()
        result=self.accept(state,actor_override='two');self.assertEqual(result.status_code,400)
        self.assertEqual(self.state().get('memories',[]),[])
    def test_disabled_suggestions_clear_without_evaluating_capacity(self):
        state=self.seed()
        def forbidden_capacity():raise AssertionError('unexpected capacity query')
        with self.capacity_override(forbidden_capacity):
            result=self.call(dict(action='memory_preferences',revision=state['revision'],enabled=False))
        self.assertEqual(result.status_code,200)
        self.assertEqual(result.get_json()['memory_suggestions'],[])
        self.assertFalse(result.get_json()['suggestions_enabled'])
    def test_capacity_failure_rolls_back_suggestion_and_revision(self):
        import inspect
        if 'limit' not in inspect.signature(memory_actions.memory.mutate).parameters:
            self.skipTest('Deployed legacy engine has no capacity override; preserve its policy')
        state=self.seed()
        with self.capacity_override(lambda:0):result=self.accept(state)
        self.assertEqual(result.status_code,409)
        latest=self.state();self.assertEqual(latest['revision'],state['revision'])
        self.assertEqual(latest['memory_suggestions'],state['memory_suggestions'])
        self.assertEqual(latest.get('memories',[]),[])
    def test_foreign_suggestion_and_natural_memory_mode_remain_rejected(self):
        state=self.seed();other=self.state('two')
        result=self.call(dict(action='memory_reject',revision=other['revision'],id='a'*32),actor='two')
        self.assertEqual(result.status_code,404)
        with patch.object(service.natural_memory,'enabled',return_value=True),patch.object(memory_actions,'handle') as handle:
            result=self.call(dict(action='memory_reject',revision=state['revision'],id='a'*32))
            self.assertEqual(result.status_code,400);handle.assert_not_called()
        self.assertEqual(len(self.state()['memory_suggestions']),1)
    def test_memory_accept_discards_only_owners_pending_turns(self):
        import time
        state=self.seed()
        with service.database() as c:
            for actor in ('one','two'):
                a=service.account(c,actor)
                c.execute('INSERT INTO turns VALUES(?,?,?,?,?,?)',(actor,'c'*32,a['thread'],'pending',time.time(),service.seal(actor,'c'*32,dict(text='pending',model='fixture',attachments=[]))))
        self.assertEqual(self.accept(state).status_code,200)
        with service.database() as c:
            rows={r['actor']:r['status'] for r in c.execute('SELECT actor,status FROM turns WHERE id=?',('c'*32,))}
        self.assertEqual(rows,{'one':'discarded','two':'pending'})
    def test_snapshot_failure_rolls_back_the_entire_write(self):
        state=self.seed()
        with patch.object(service,'snapshot',side_effect=RuntimeError('fixture readback failure')):
            response=self.accept(state)
        self.assertEqual(response.status_code,503)
        latest=self.state()
        self.assertEqual(latest['revision'],state['revision'])
        self.assertEqual(latest.get('memories',[]),[])
        self.assertEqual(latest['memory_suggestions'],state['memory_suggestions'])

    def test_legacy_engine_receives_no_new_keyword(self):
        state=self.seed()
        original=memory_actions.memory.mutate
        def legacy(a,action,body,source='manual',turn=None):
            return original(a,action,body,source,turn)
        with patch.object(memory_actions.memory,'mutate',legacy):
            with service.database() as c:
                a=service.account(c,'one')
                body=dict(action='memory_accept',revision=a['revision'],id='a'*32,content='Prefers tea',enabled=True,expires_at=None,pinned=False,replaces=[],keep_both=False)
                result=memory_actions.handle(service,c,'one',a,body)
                self.assertEqual(result['memories'][0]['content'],'Prefers tea')


class MemoryAcrossChats(unittest.TestCase):
    call=fixture.Sessions.call
    state=fixture.Sessions.state
    setUp=fixture.Sessions.setUp

    def test_main_side_correction_forgetting_and_second_account(self):
        def action(state, name, **values):
            response=self.call(dict(action=name,revision=state['revision'],**values))
            self.assertEqual(response.status_code,200,response.get_json())
            return response.get_json()

        def command(state, identifier, text):
            return action(state,'send',thread=state['thread'],id=identifier,text=text,consent=True)

        main=self.state()
        saved=command(main,'a'*32,'remember: Harbor tea')
        self.assertEqual(saved['memories'][0]['origin'],dict(kind='conversation',thread=main['thread'],turn='a'*32))
        side=action(saved,'restart')
        self.assertNotEqual(main['thread'],side['thread'])
        self.assertEqual(side['memories'],saved['memories'])
        changed=command(side,'b'*32,'change memory: Harbor tea => Harbor coffee')
        back=action(changed,'select',thread=main['thread'])
        item=back['memories'][0]
        self.assertEqual(item['summary'],'Harbor coffee')
        self.assertEqual(item['origin'],dict(kind='conversation',thread=side['thread'],turn='b'*32))
        self.assertFalse(self.state('two')['memories'])
        forgotten=command(back,'c'*32,'forget: Harbor coffee')
        self.assertFalse(forgotten['memories'])
        self.assertFalse(action(forgotten,'select',thread=side['thread'])['memories'])
        seen=[]
        async def generate(settings,history,text,thread,**kwargs):
            seen.append((history, kwargs['memories']))
            return 'No current entry.', {}
        with patch.object(service,'generate',generate):
            command(self.state(),'d'*32,'What is my usual drink?')
        self.assertEqual(seen,[([],[])])


class CohortTransition(unittest.TestCase):
    call=fixture.Sessions.call
    state=fixture.Sessions.state
    setUp=fixture.Sessions.setUp

    def test_allowlisting_preserves_legacy_records_pending_choices_and_opt_out(self):
        from unittest.mock import patch
        initial=self.state()
        saved=self.call(dict(action='memory_save',revision=initial['revision'],id='c'*32,content='legacy tea',enabled=True)).get_json()
        with service.database() as c:
            owner=service.account(c,'one')
            owner['memory_suggestions']=[dict(id='b'*32,content='tea pending',turn='source')]
            service.save(c,'one',owner)
        cohort=lambda actor,key,server,account=None: actor=='one' and (account is None or service.natural_memory.compatible_account(account))
        with patch.object(service.natural_memory,'enabled',side_effect=cohort):
            self.assertEqual(self.state()['memories'],saved['memories'])
            self.assertEqual(len(self.state()['memory_suggestions']),1)
            result=self.call(dict(action='memory_preferences',revision=self.state()['revision'],enabled=False))
            self.assertEqual(result.status_code,200)
            self.assertFalse(result.get_json()['suggestions_enabled'])
            self.assertFalse(result.get_json()['memory_suggestions'])
            self.assertEqual(result.get_json()['memories'][0]['content'],'legacy tea')
        self.assertFalse(self.state()['suggestions_enabled'])
        self.assertFalse(self.state('two')['memories'])
