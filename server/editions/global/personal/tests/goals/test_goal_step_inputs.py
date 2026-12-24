# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Approved cross-service searches use persisted evidence without replay."""
import copy
import unittest
from unittest.mock import patch

from guduu_personal.goals import goal_automation as flow
from guduu_personal.goals import goal_followup
from guduu_personal.goals import goal_operations as ops
import test_goal_automation as fixture


class StepInputs(unittest.TestCase):
    setUp = fixture.GoalAutomation.setUp
    tearDown = fixture.GoalAutomation.tearDown
    create = fixture.GoalAutomation.create
    approve = fixture.GoalAutomation.approve
    goal_value = fixture.GoalAutomation.goal_value
    run_ready = fixture.GoalAutomation.run_ready
    def prepare(self):
        self.create()
        _, record = flow.load(self.app, self.c, 'owner', self.goal)
        record['goal']['milestones'][1]['operation'] = {
            'name': 'notion.search', 'arguments': {'query': ''}, 'acceptance': 'read_ready',
            'inputs': {'query': {'dependency': 0, 'path': ['items', 0, 'subject']}}}
        goal_followup.save(self.app, self.c, 'owner', record)
        self.c.commit()
        self.approve()

    def source(self, subject='Project Alpha', partial=False):
        with patch.object(ops, 'run', return_value={'status': 'ready', 'items': [{'subject': subject}], 'partial': partial}):
            flow.tick(self.app, self.now)

    def prepare_read(self, name, source, field, path=None):
        self.create()
        _, record = flow.load(self.app, self.c, 'owner', self.goal)
        steps = record['goal']['milestones']
        steps[0]['operation'] = {'name': source, 'arguments': {'query': 'Project'} if source == 'notion.search' else {}, 'acceptance': 'read_ready'}
        steps[1]['operation'] = {'name': name, 'arguments': {field: ''}, 'acceptance': 'read_ready',
                                'inputs': {field: {'dependency': 0, 'path': path or ['items', 0, 'id']}}}
        goal_followup.save(self.app, self.c, 'owner', record); self.c.commit()
        self.approve()

    def assert_read(self, name, source, field, ident):
        self.prepare_read(name, source, field)
        with patch.object(ops, 'run', return_value={'status': 'ready', 'items': [{'id': ident}], 'partial': False}):
            flow.tick(self.app, self.now)
        with patch.object(ops, 'run', side_effect=self.run_ready) as execute:
            flow.tick(self.app, self.now+1); flow.tick(self.app, self.now+2)
        self.assertEqual(execute.call_count, 1)
        self.assertEqual(execute.call_args.args[2]['arguments'], {field: ident})

    def test_search_page_reads_exact_verified_id_once(self):
        self.assert_read('notion.page', 'notion.search', 'page_id', 'aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee')

    def test_list_history_reads_exact_verified_id_once(self):
        self.assert_read('slack.history', 'slack.list', 'channel', 'C12345678')

    def test_object_read_rejects_wrong_source_or_field_before_approval(self):
        for source, path in [('gmail.read', ['items', 0, 'id']), ('notion.search', ['items', 0, 'title'])]:
            with self.subTest(source=source, path=path), self.assertRaises(self.app.Rejected):
                self.prepare_read('notion.page', source, 'page_id', path)

    def test_malformed_verified_object_id_never_dispatches(self):
        self.prepare_read('slack.history', 'slack.list', 'channel')
        with patch.object(ops, 'run', return_value={'status': 'ready', 'items': [{'id': '../private'}]}):
            flow.tick(self.app, self.now)
        with patch.object(ops, 'run') as execute: flow.tick(self.app, self.now+1)
        execute.assert_not_called()
        self.assertEqual(self.goal_value()['execution']['reason'], 'INPUT_VALUE_INVALID')

    def test_approved_handoff_uses_saved_value_and_provenance(self):
        self.prepare(); self.source()
        with patch.object(ops, 'run', side_effect=self.run_ready) as execute:
            flow.tick(self.app, self.now + 1)
            flow.tick(self.app, self.now + 2)
        self.assertEqual(execute.call_count, 1)
        self.assertEqual(execute.call_args.args[2], {'name': 'notion.search', 'arguments': {'query': 'Project Alpha'}, 'acceptance': 'read_ready'})
        row = self.c.execute("SELECT * FROM personal_goal_runs WHERE step=?", (self.goal_value()['milestones'][1]['id'],)).fetchone()
        data = self.app.unseal('owner', 'goal-run:' + row['id'], row['document'])
        self.assertEqual(data['input_receipts'][0]['path'], ['items', 0, 'subject'])
        self.assertEqual(len(data['input_receipts'][0]['digest']), 64)
        self.assertEqual(self.goal_value()['status'], 'completed')

    def rejected_value(self, value):
        self.prepare(); self.source(value)
        with patch.object(ops, 'run') as execute:
            flow.tick(self.app, self.now + 1); flow.tick(self.app, self.now + 2)
        execute.assert_not_called()
        self.assertFalse(self.goal_value()['milestones'][1]['completed'])

    def test_empty_value_stops(self): self.rejected_value('')
    def test_oversized_value_stops(self): self.rejected_value('x' * 201)
    def test_non_string_value_stops(self): self.rejected_value({'not': 'text'})

    def test_source_permission_revoke_blocks_handoff(self):
        self.prepare(); self.source()
        with patch.object(ops, 'binding', return_value='revoked'), patch.object(ops, 'run') as execute:
            flow.tick(self.app, self.now + 1)
        execute.assert_not_called()
        self.assertEqual(self.goal_value()['execution']['reason'], 'INPUT_PERMISSION_CHANGED')

    def test_changed_receipt_blocks_handoff(self):
        self.prepare(); self.source()
        row = self.c.execute('SELECT * FROM personal_goal_runs').fetchone()
        data = self.app.unseal('owner', 'goal-run:' + row['id'], row['document'])
        data['result']['items'][0]['subject'] = 'Changed'
        self.c.execute('UPDATE personal_goal_runs SET document=? WHERE id=?', (self.app.seal('owner', 'goal-run:' + row['id'], data), row['id']))
        self.c.commit()
        with patch.object(ops, 'run') as execute: flow.tick(self.app, self.now + 1)
        execute.assert_not_called()
        self.assertEqual(self.goal_value()['execution']['reason'], 'INPUT_RESULT_CHANGED')

    def test_partial_source_waits_for_explicit_review(self):
        self.prepare(); self.source(partial=True)
        with patch.object(ops, 'run') as execute: flow.tick(self.app, self.now + 1)
        execute.assert_not_called()
        event = flow.projection(self.app, self.c, 'owner')['events'][0]
        flow.review(self.app, 'owner', dict(action='goal_automation_review', run=event['id'], revision=event['revision']))
        with patch.object(ops, 'run', side_effect=self.run_ready) as execute: flow.tick(self.app, self.now + 2)
        self.assertEqual(execute.call_count, 1)

    def test_revoke_during_search_does_not_complete_step(self):
        self.prepare(); self.source()
        def execute(*args, **kwargs):
            self.binding.stop()
            self.binding = patch.object(ops, 'binding', return_value='revoked')
            self.binding.start(); self.addCleanup(self.binding.stop)
            return self.run_ready()
        with patch.object(ops, 'run', side_effect=execute): flow.tick(self.app, self.now + 1)
        self.assertFalse(self.goal_value()['milestones'][1]['completed'])

    def test_claim_crash_does_not_repeat_search(self):
        self.prepare(); self.source()
        flow.claim(self.app, 'owner', self.goal, self.now + 1)
        with patch.object(ops, 'run') as execute: flow.tick(self.app, self.now + 101)
        execute.assert_not_called()
        self.assertFalse(self.goal_value()['milestones'][1]['completed'])

    def test_prior_grant_result_cannot_supply_new_grant(self):
        self.prepare(); self.source()
        self.c.execute("UPDATE personal_goal_runs SET grant_id='old'")
        self.c.commit()
        with patch.object(ops, 'run') as execute: flow.tick(self.app, self.now + 1)
        execute.assert_not_called()
        self.assertEqual(self.goal_value()['execution']['reason'], 'INPUT_RESULT_UNAVAILABLE')

    def test_other_actor_result_cannot_supply_input(self):
        self.prepare(); self.source()
        self.c.execute("UPDATE personal_goal_runs SET actor='someone_else'")
        self.c.commit()
        with patch.object(ops, 'run') as execute: flow.tick(self.app, self.now + 1)
        execute.assert_not_called()

    def test_manual_completion_is_not_provider_evidence(self):
        self.prepare()
        _, record = flow.load(self.app, self.c, 'owner', self.goal)
        record['goal']['milestones'][0].update(completed=True, completion_evidence={'source': 'user', 'text': 'done'})
        goal_followup.save(self.app, self.c, 'owner', record); self.c.commit()
        with patch.object(ops, 'run') as execute: flow.tick(self.app, self.now + 1)
        execute.assert_not_called()
        self.assertEqual(self.goal_value()['execution']['reason'], 'INPUT_RESULT_UNAVAILABLE')

    def test_invalid_dependency_prevents_approval(self):
        self.prepare()
        _, record = flow.load(self.app, self.c, 'owner', self.goal)
        record['goal']['milestones'][1]['operation']['inputs']['query']['dependency'] = 1
        goal_followup.save(self.app, self.c, 'owner', record); self.c.commit()
        with self.assertRaises(self.app.Rejected): self.approve()

    def test_result_read_requires_source_permission_too(self):
        self.prepare(); self.source()
        with patch.object(ops, 'run', side_effect=self.run_ready): flow.tick(self.app, self.now + 1)
        run = self.c.execute('SELECT id FROM personal_goal_runs WHERE step=?', (self.goal_value()['milestones'][1]['id'],)).fetchone()[0]
        def binding(app, actor, op): return 'revoked' if op['name']=='gmail.read' else 'current'
        with patch.object(ops, 'binding', side_effect=binding), self.assertRaises(self.app.Rejected):
            flow.result(self.app, 'owner', {'action':'goal_automation_result','run':run})

    def test_planner_receives_reference_schema_but_router_does_not(self):
        import json
        from guduu_personal.context import conversation_judgment as judgment
        from unittest.mock import Mock
        response=Mock(status_code=200, content=b'fixture')
        response.json.return_value={'choices':[{'finish_reason':'stop','message':{'content':json.dumps(judgment.fallback())}}]}
        for planning in (True, False):
            with patch.object(judgment.httpx, 'Client') as client, patch.object(judgment.usage_transport, 'post', return_value=response) as post:
                judgment.choose({}, 'Plan', [], goals=[], ideas=[], planning_only=planning, routing_only=not planning)
            self.assertEqual(client.call_args.kwargs['timeout'].read, 60 if planning else 15)
            prompt=post.call_args.kwargs['messages'][0]['content']
            self.assertEqual('inputs={query:' in prompt, planning)

    def test_ref_validation_rejects_commands_destinations_and_unbounded_paths(self):
        good = {'name': 'notion.search', 'arguments': {'query': ''}, 'acceptance': 'read_ready',
                'inputs': {'query': {'dependency': 0, 'path': ['items', 0, 'subject']}}}
        self.assertTrue(ops.valid(good))
        for ref in ({'dependency': True, 'path': ['subject']}, {'dependency': -1, 'path': ['subject']},
                    {'dependency': 0, 'path': ['items', -1]}, {'dependency': 0, 'path': ['a'] * 7},
                    {'dependency': 0, 'path': []}):
            bad = copy.deepcopy(good); bad['inputs']['query'] = ref
            self.assertFalse(ops.valid(bad))
        command = {'name': 'cloud.command', 'arguments': {'workspace': 'a' * 32, 'command': ''}, 'acceptance': 'exit_zero',
                   'inputs': {'command': good['inputs']['query']}}
        self.assertFalse(ops.valid(command))


    def prepare_repository_read(self, name='github.browse', source='github.repositories', path=None):
        self.create()
        _,record=flow.load(self.app,self.c,'owner',self.goal)
        steps=record['goal']['milestones']
        steps[0]['operation']={'name':source,'arguments':{},'acceptance':'read_ready'}
        args={'repository':'', 'path':'README.md'} if name=='github.browse' else {'repository':'','query':'FIXME'}
        steps[1]['operation']={'name':name,'arguments':args,'acceptance':'read_ready',
            'inputs':{'repository':{'dependency':0,'path':path or ['items',0,'name']}}}
        goal_followup.save(self.app,self.c,'owner',record);self.c.commit();self.approve()

    def test_repository_inventory_handoff_keeps_exact_name_and_path(self):
        for name in ('github.browse','github.search'):
            with self.subTest(name=name):
                self.tearDown();self.setUp();self.prepare_repository_read(name)
                with patch.object(ops,'run',return_value={'status':'ready','items':[{'name':'Owner/Project'}],'partial':False}):flow.tick(self.app,self.now)
                with patch.object(ops,'run',side_effect=self.run_ready) as execute:
                    flow.tick(self.app,self.now+1);flow.tick(self.app,self.now+2)
                self.assertEqual(execute.call_count,1)
                args=execute.call_args.args[2]['arguments']
                self.assertEqual(args,{'repository':'Owner/Project',**({'path':'README.md'} if name=='github.browse' else {'query':'FIXME'})})

    def test_repository_handoff_rejects_foreign_source_and_wrong_field(self):
        for source,path in [('gmail.read',['items',0,'name']),('github.repositories',['items',0,'private'])]:
            with self.subTest(source=source),self.assertRaises(self.app.Rejected):
                self.prepare_repository_read(source=source,path=path)

    def test_repository_handoff_rejects_malformed_name_without_dispatch(self):
        self.prepare_repository_read()
        with patch.object(ops,'run',return_value={'status':'ready','items':[{'name':'https://private.invalid'}],'partial':False}):flow.tick(self.app,self.now)
        with patch.object(ops,'run') as execute:flow.tick(self.app,self.now+1)
        execute.assert_not_called();self.assertEqual(self.goal_value()['execution']['reason'],'INPUT_VALUE_INVALID')
