# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Owner-approved scheduled routines: grants, slots, single runs and private delivery."""
import base64
import hashlib
import json
import unittest
import uuid
from unittest.mock import patch
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
import test_goal_automation as fixture
from guduu_personal.goals import routines
from guduu_personal.goals import goal_notifications as notices
from guduu_personal.catalog import feature_cards


def spec(**changes):
    value = {'id': str(uuid.UUID(int=1)), 'name': 'Morning words', 'instruction': 'Give me one encouraging sentence.',
             'schedule': {'timezone': 'UTC', 'hour': 13, 'minute': 0, 'weekdays': [1, 2, 3, 4, 5]}}
    value.update(changes)
    return value


class Routines(unittest.TestCase):
    def setUp(self):
        fixture.GoalAutomation.setUp(self)
        self.app.metering_available = lambda actor: True
        for target in ('guduu_personal.privacy.privacy_pairing.required', 'guduu_personal.privacy.privacy_tasks.enabled'):
            p = patch(target, return_value=False); p.start(); self.addCleanup(p.stop)
        self.calls = []
        def generate(app, actor, account, value, run, now):
            self.calls.append(run)
            return 'Keep going.'
        p = patch.object(routines, 'generate', side_effect=generate); p.start(); self.addCleanup(p.stop)
        # 2026-11-30 is a Monday; self.now is 12:00 UTC.
    tearDown = fixture.GoalAutomation.tearDown

    def revision(self):
        with self.app.database() as c:
            return routines.projection(self.app, c, 'owner', self.now)['revision']

    def save(self, value=None, proof=None):
        return routines.save(self.app, 'owner', routines.validate(self.app, value or spec()), proof, self.revision(), now=self.now)

    def items(self, now=None):
        with self.app.database() as c:
            return routines.projection(self.app, c, 'owner', now or self.now)['items']

    def runs(self):
        return self.c.execute('SELECT slot,state FROM personal_routine_runs ORDER BY created,slot').fetchall()

    def test_digest_is_a_fixed_language_neutral_binding(self):
        value = routines.validate(self.app, spec(name='晨\u95f4提醒', instruction='用中文/English \u8bf4一句\u8bdd'))
        lines = ['guduu-routine-v1', hashlib.sha256('晨\u95f4提醒'.encode()).hexdigest(),
                 hashlib.sha256('用中文/English \u8bf4一句\u8bdd'.encode()).hexdigest(), hashlib.sha256(b'UTC').hexdigest(),
                 '13', '00', '1,2,3,4,5']
        self.assertEqual(routines.digest(value), hashlib.sha256('\n'.join(lines).encode()).hexdigest())
        # Shared vector with the Apple client (RoutineGrantTests).
        shared = routines.validate(self.app, spec(name='晨\u95f4提醒', instruction='每天早上\u7ed9我一句鼓\u52b1',
                                                  schedule={'timezone': 'Asia/Shanghai', 'hour': 7, 'minute': 30, 'weekdays': [5, 1, 3]}))
        self.assertEqual(routines.digest(shared), '4dffbd2cf0e684785dd440f42b2a681d79bb1b33e2bbb18c3cebafb34b207359')
        reordered = routines.validate(self.app, spec(schedule={'timezone': 'UTC', 'hour': 13, 'minute': 0, 'weekdays': [5, 1, 3, 2, 4]}))
        self.assertEqual(routines.digest(reordered), routines.digest(routines.validate(self.app, spec())))

    def test_validation_rejects_malformed_specs(self):
        for bad in (spec(id='not-a-uuid'), spec(name=' '), spec(instruction='x' * 2001),
                    spec(schedule={'timezone': 'UTC', 'hour': 24, 'minute': 0, 'weekdays': [1]}),
                    spec(schedule={'timezone': 'UTC', 'hour': 9, 'minute': 0, 'weekdays': []}),
                    spec(schedule={'timezone': 'UTC', 'hour': 9, 'minute': 0, 'weekdays': [0]}),
                    spec(schedule={'timezone': 'UTC', 'hour': 9, 'minute': 0, 'weekdays': [1, 1]}),
                    {**spec(), 'extra': 1}):
            with self.assertRaises(fixture.fixture.Rejected):
                routines.validate(self.app, bad)
        with self.assertRaises(fixture.fixture.Rejected) as error:
            routines.validate(self.app, spec(schedule={'timezone': 'Mars/Base', 'hour': 9, 'minute': 0, 'weekdays': [1]}))
        self.assertEqual(error.exception.code, 'INVALID_TIMEZONE')

    def test_slot_runs_once_and_delivers_privately(self):
        self.save()
        self.assertEqual(routines.tick(self.app, self.now), 0)
        self.assertEqual(self.runs(), [])
        slot = self.now + 3600
        with patch.object(notices.httpx, 'Client') as client:
            self.assertEqual(routines.tick(self.app, slot + 60), 1)
            self.assertEqual(routines.tick(self.app, slot + 120), 0)
            http = client.return_value.__enter__.return_value
            http.put.return_value.json.return_value = {'event_id': '$routine'}
            self.assertEqual(notices.tick(self.app, slot + 180), 1)
            body = http.put.call_args.kwargs['json']
        self.assertEqual(len(self.calls), 1)
        self.assertEqual([tuple(r) for r in self.runs()], [('2026-11-30T13:00', 'succeeded')])
        self.assertEqual(body['body'], 'Morning words\n\nKeep going.')
        self.assertEqual(body['co.guduu.goal_reminder.v1']['kind'], 'routine')
        item = self.items(slot + 200)[0]
        self.assertEqual(item['runs'][0]['output'], 'Keep going.')
        self.assertEqual(item['next_run_at'], slot + 86400)

    def test_weekday_filter_catch_up_and_no_backfill_before_approval(self):
        self.save(spec(schedule={'timezone': 'UTC', 'hour': 13, 'minute': 0, 'weekdays': [2]}))
        routines.tick(self.app, self.now + 3600 + 60)
        self.assertEqual(self.runs(), [])  # Monday is not selected; last Tuesday predates approval.
        tuesday = self.now + 86400 + 3600
        routines.tick(self.app, tuesday + routines.CATCH_UP + 60)
        self.assertEqual([tuple(r) for r in self.runs()], [('2026-12-01T13:00', 'missed')])
        self.assertEqual(self.calls, [])

    def test_failed_dispatch_is_uncertain_and_never_replayed(self):
        self.save()
        with patch.object(routines, 'generate', side_effect=RuntimeError('timeout')):
            routines.tick(self.app, self.now + 3660)
        routines.tick(self.app, self.now + 3720)
        self.assertEqual([tuple(r) for r in self.runs()], [('2026-11-30T13:00', 'uncertain')])
        self.assertEqual(self.calls, [])
        self.assertEqual(self.c.execute('SELECT COUNT(*) FROM personal_goal_outbox').fetchone()[0], 0)

    def test_pause_revokes_and_change_requires_new_approval(self):
        self.save()
        routines.pause(self.app, 'owner', spec()['id'], self.revision())
        routines.tick(self.app, self.now + 3660)
        self.assertEqual(self.runs(), [])
        self.assertFalse(self.items()[0]['enabled'])
        with self.assertRaises(fixture.fixture.Rejected):
            routines.run_now(self.app, 'owner', spec()['id'], self.revision())
        # A stored change without a new grant is never treated as approved.
        self.save()
        with self.app.database() as c:
            row, value = routines.load(self.app, c, 'owner', spec()['id'])
            value['instruction'] = 'Send my contacts a message.'
            routines.store(self.app, c, 'owner', value, created=row['created'])
        self.assertFalse(self.items()[0]['enabled'])
        routines.tick(self.app, self.now + 3660)
        self.assertEqual(self.calls, [])

    def test_scope_change_between_claim_and_run_cancels_without_a_call(self):
        self.save()
        with self.app.database() as c:
            routines.schedule_due(self.app, self.now + 3660)
        routines.pause(self.app, 'owner', spec()['id'], self.revision())
        routines.execute(self.app, self.now + 3660)
        self.assertEqual(self.calls, [])
        self.assertEqual([r['state'] for r in self.runs()], ['cancelled'])

    def test_protected_node_routes_through_gateway_and_blocks_on_refusal(self):
        self.save()
        with patch('guduu_personal.privacy.privacy_tasks.enabled', return_value=True):
            with self.app.database() as c:
                state = routines.projection(self.app, c, 'owner')['availability']
            self.assertEqual((state['state'], state['privacy_review']), ('available', 'privacy_gateway_routine_run'))
            # An older gateway rejects the unknown prompt before anything is sent.
            with patch.object(routines, 'generate', side_effect=RuntimeError('LOCAL_PRIVACY_PAYLOAD_UNSUPPORTED')):
                routines.tick(self.app, self.now + 3660)
        self.assertEqual([r['state'] for r in self.runs()], ['blocked'])
        self.assertEqual(self.items()[0]['runs'][0]['reason'], 'privacy_gateway_rejected')
        self.assertEqual(self.c.execute('SELECT COUNT(*) FROM personal_goal_outbox').fetchone()[0], 0)
        routines.tick(self.app, self.now + 3720)
        self.assertEqual(self.calls, [])

    def test_metering_is_required(self):
        self.save()
        self.app.metering_available = lambda actor: False
        routines.tick(self.app, self.now + 3660)
        self.assertEqual(self.calls, [])
        self.assertEqual(self.items()[0]['runs'][0]['reason'], 'metering_required')

    def test_manual_runs_are_limited_per_day(self):
        self.save()
        for _ in range(routines.MANUAL_RUNS_PER_DAY):
            routines.run_now(self.app, 'owner', spec()['id'], self.revision(), now=self.now)
            routines.execute(self.app, self.now)
        with self.assertRaises(fixture.fixture.Rejected) as error:
            routines.run_now(self.app, 'owner', spec()['id'], self.revision(), now=self.now)
        self.assertEqual(error.exception.code, 'ROUTINE_RUN_LIMIT')
        self.assertEqual(len(self.calls), routines.MANUAL_RUNS_PER_DAY)

    def test_routine_limit_owner_scope_and_stale_revision(self):
        for n in range(routines.MAX_ROUTINES):
            self.save(spec(id=str(uuid.UUID(int=100 + n))))
        with self.assertRaises(fixture.fixture.Rejected) as error:
            self.save(spec(id=str(uuid.UUID(int=999))))
        self.assertEqual(error.exception.code, 'ROUTINE_LIMIT')
        with self.assertRaises(fixture.fixture.Rejected) as error:
            routines.save(self.app, 'owner', routines.validate(self.app, spec()), None, 'stale')
        self.assertEqual(error.exception.status, 409)
        with self.app.database() as c:
            self.assertEqual(routines.projection(self.app, c, 'another')['items'], [])

    def test_deleted_routine_output_is_not_delivered(self):
        self.save()
        routines.tick(self.app, self.now + 3660)
        routines.delete(self.app, 'owner', spec()['id'], self.revision())
        with patch.object(notices.httpx, 'Client') as client:
            self.assertEqual(notices.tick(self.app, self.now + 3720), 0)
            client.assert_not_called()


class DeviceGrant(Routines):
    def setUp(self):
        super().setUp()
        from guduu_personal.privacy import privacy_pairing
        self.key = Ed25519PrivateKey.generate()
        self.app.SERVER = 'https://node.test'
        public = self.key.public_key().public_bytes_raw()
        self.device = {'device': 'a' * 64, 'generation': 'g1', 'state': 'paired', 'fingerprint': 'f',
                       'binding': privacy_pairing.binding(self.app, 'owner'), 'public_key': base64.b64encode(public).decode()}
        p = patch.object(privacy_pairing, 'records', return_value=[self.device]); p.start(); self.addCleanup(p.stop)
        p = patch.object(privacy_pairing, 'required', return_value=True); p.start(); self.addCleanup(p.stop)

    def proof(self, value, key=None):
        message = routines.grant_message(self.app, 'owner', self.device, routines.validate(self.app, value))
        parts = json.loads(message)
        self.assertEqual(parts[:2], ['guduu-privacy-pair-v1', 'routine-grant'])
        signature = (key or self.key).sign(message)
        return {'device': self.device['device'], 'generation': 'g1', 'signature': base64.b64encode(signature).decode()}

    def test_device_signature_binds_the_exact_content(self):
        with self.assertRaises(fixture.fixture.Rejected) as error:
            self.save()
        self.assertEqual(error.exception.code, 'PRIVACY_DEVICE_REQUIRED')
        with self.assertRaises(fixture.fixture.Rejected) as error:
            self.save(proof=self.proof(spec(instruction='Something else.')))
        self.assertEqual(error.exception.code, 'PRIVACY_DEVICE_SIGNATURE_INVALID')
        with self.assertRaises(fixture.fixture.Rejected) as error:
            self.save(proof=self.proof(spec(), key=Ed25519PrivateKey.generate()))
        self.assertEqual(error.exception.code, 'PRIVACY_DEVICE_SIGNATURE_INVALID')
        saved = self.save(proof=self.proof(spec()))
        self.assertEqual(saved['grant']['device']['device'], self.device['device'])
        self.assertTrue(self.items()[0]['device_bound'])

    def test_revoked_device_stops_runs(self):
        self.save(proof=self.proof(spec()))
        self.device['state'] = 'revoked'
        with self.app.database() as c:
            routines.schedule_due(self.app, self.now + 3660)
            row = c.execute('SELECT id FROM personal_routine_runs').fetchone()
            c.execute("UPDATE personal_routine_runs SET state='running' WHERE id=?", (row['id'],))
            self.assertFalse(routines.allowed(self.app, c, 'owner', row['id']))

    def test_dispatch_checks_the_routine_grant_device(self):
        from guduu_personal.billing import task_budget
        saved = self.save(proof=self.proof(spec()))
        with self.app.database() as c:
            routines.schedule_due(self.app, self.now + 3660)
            run = c.execute('SELECT id FROM personal_routine_runs').fetchone()['id']
            c.execute("UPDATE personal_routine_runs SET state='running' WHERE id=?", (run,))
        context = task_budget.begin(self.app, 'owner', run)
        background = task_budget.background_scope.set('routine')
        try:
            with self.assertRaises(RuntimeError) as error:
                task_budget.ensure_dispatch()
            self.assertEqual(str(error.exception), 'PRIVACY_DEVICE_REQUIRED')
            device = routines._device.set(saved['grant']['device'])
            try:
                task_budget.ensure_dispatch()
                self.device['generation'] = 'g2'
                with self.assertRaises(RuntimeError) as error:
                    task_budget.ensure_dispatch()
                self.assertEqual(str(error.exception), 'TASK_STOPPED')
            finally:
                routines._device.reset(device)
        finally:
            task_budget.background_scope.reset(background)
            task_budget.end(context)

    # Inherited unsigned-save tests do not apply when a device is required.
    test_slot_runs_once_and_delivers_privately = None
    test_weekday_filter_catch_up_and_no_backfill_before_approval = None
    test_failed_dispatch_is_uncertain_and_never_replayed = None
    test_pause_revokes_and_change_requires_new_approval = None
    test_scope_change_between_claim_and_run_cancels_without_a_call = None
    test_protected_node_routes_through_gateway_and_blocks_on_refusal = None
    test_metering_is_required = None
    test_manual_runs_are_limited_per_day = None
    test_routine_limit_owner_scope_and_stale_revision = None
    test_deleted_routine_output_is_not_delivered = None


class FeatureCard(Routines):
    def apply(self, command, proof=None):
        token = feature_cards.read(self.app, 'owner', 'routines')['token']
        body = {'action': 'feature_card_apply', 'revision': '', 'token': token, 'command': command, 'consent': True}
        if proof is not None:
            body['device_proof'] = proof
        return feature_cards.handle(self.app, 'owner', body)

    def test_card_saves_pauses_runs_and_deletes_with_readback(self):
        result = self.apply({'operation': 'routine_save', 'routine': spec()})
        self.assertEqual(result['feature_receipt']['status'], 'saved')
        self.assertTrue(result['feature_state']['value']['items'][0]['enabled'])
        self.apply({'operation': 'routine_run_now', 'id': spec()['id']})
        self.apply({'operation': 'routine_pause', 'id': spec()['id']})
        self.assertFalse(feature_cards.read(self.app, 'owner', 'routines')['value']['items'][0]['enabled'])
        self.apply({'operation': 'routine_delete', 'id': spec()['id']})
        self.assertEqual(feature_cards.read(self.app, 'owner', 'routines')['value']['items'], [])

    def test_device_proof_is_only_accepted_on_routine_save(self):
        self.apply({'operation': 'routine_save', 'routine': spec()})
        with self.assertRaises(fixture.fixture.Rejected):
            self.apply({'operation': 'routine_pause', 'id': spec()['id']}, proof={'device': 'x', 'generation': 'g', 'signature': 's'})

    def test_routine_commands_need_client_support_in_the_prompt(self):
        surface = {'actions': ['app.feature_update'], 'context': 'c'}
        self.assertNotIn('routine_save', feature_cards.prompt(surface))
        self.assertIn('routine_save', feature_cards.prompt({**surface, 'routine_cards': True}))


class GatewayAuthority(unittest.TestCase):
    URL = 'https://platform.test/v1/chat/completions'

    def setUp(self):
        from guduu_personal.billing import task_budget
        self.task_budget = task_budget
        p = patch('guduu_personal.privacy.privacy_boundary.platform_route', return_value=(self.URL, 'm', 'r')); p.start(); self.addCleanup(p.stop)
        self.messages = [{'role': 'system', 'content': routines.PROMPT}, {'role': 'user', 'content': '{}'}]
        self.payload = {'model': 'guduu-route.x', 'messages': self.messages, 'stream': False, 'max_tokens': 1500}

    def pinned(self, scope='routine'):
        background = self.task_budget.background_scope.set(scope)
        call = routines._call.set((self.URL, 'guduu-route.x', self.messages, 'run-1'))
        self.addCleanup(self.task_budget.background_scope.reset, background)
        self.addCleanup(routines._call.reset, call)

    def test_prompt_digest_is_pinned_by_the_gateway(self):
        # Changing the prompt needs the matching Sovereign AI ROUTINE_RUN_DIGEST update.
        self.assertEqual(hashlib.sha256(routines.PROMPT.encode()).hexdigest(),
                         'ddfb088131e94f560cb7547c8d01d78eb0d999709f11b8b228455b671c89831c')

    def test_authority_covers_only_the_exact_pinned_run(self):
        self.assertIsNone(routines.authority(self.URL, self.payload))
        self.pinned()
        self.assertEqual(routines.authority(self.URL, self.payload), 'run-1')
        for changed in (dict(self.payload, max_tokens=1501), dict(self.payload, stream=True), dict(self.payload, tools=[]),
                        dict(self.payload, messages=self.messages + [{'role': 'user', 'content': 'more'}]),
                        dict(self.payload, model='guduu-route.other')):
            self.assertIsNone(routines.authority(self.URL, changed))
        self.assertIsNone(routines.authority(self.URL + '?x=1', self.payload))

    def test_authority_needs_the_routine_background_scope(self):
        self.pinned('investigation')
        self.assertIsNone(routines.authority(self.URL, self.payload))

    def test_chat_send_must_return_the_routine_run_authority(self):
        from guduu_personal.privacy import privacy_tasks
        self.pinned()
        body = {'scope': 's' * 64, 'target': self.URL}
        with patch('guduu_personal.privacy.privacy_boundary.envelope', return_value=body), \
                patch('guduu_personal.privacy.privacy_boundary.consume_for_dispatch', return_value='sent') as sent:
            for wrong in ('current_conversation_send', 'goal_evidence_analysis', None):
                with patch('guduu_personal.privacy.privacy_boundary.gateway', return_value=dict(body, authority=wrong)):
                    with self.assertRaises(RuntimeError):
                        privacy_tasks.consume_for_dispatch(self.URL, {}, self.payload)
            sent.assert_not_called()
            with patch('guduu_personal.privacy.privacy_boundary.gateway', return_value=dict(body, authority='routine_run')) as gateway:
                self.assertEqual(privacy_tasks.consume_for_dispatch(self.URL, {}, self.payload), 'sent')
            self.assertEqual(gateway.call_args.args[0], 'chat-send')

    def test_routine_runs_are_not_covered_as_ordinary_turns(self):
        from guduu_personal.privacy import ordinary_turn
        self.pinned()
        with patch.object(ordinary_turn, 'active', return_value=True), patch.object(ordinary_turn, '_platform_url', return_value=True):
            self.assertFalse(ordinary_turn.covers(self.URL, self.payload))


class Generate(unittest.TestCase):
    def test_one_bounded_tool_free_call(self):
        from types import SimpleNamespace
        settings = {'endpoint': 'https://platform.test/v1', 'model': 'm', '_meter': object()}
        app = SimpleNamespace(model_settings=lambda *a, **k: settings)
        value = routines.validate(SimpleNamespace(Rejected=ValueError), spec())
        response = SimpleNamespace(raise_for_status=lambda: None,
                                   json=lambda: {'choices': [{'message': {'content': ' Hello. '}}]})
        with patch('platform_endpoint.approved_endpoint', return_value=True), \
                patch('guduu_personal.billing.task_budget.ensure_dispatch'), \
                patch('guduu_personal.billing.usage_transport.post', return_value=response) as post:
            self.assertEqual(routines.generate(app, 'owner', {}, value, 'run', 1764504000), 'Hello.')
        kwargs = post.call_args.kwargs
        self.assertEqual(kwargs['max_tokens'], routines.MAX_TOKENS)
        self.assertEqual(kwargs['messages'][0]['content'], routines.PROMPT)
        self.assertEqual(json.loads(kwargs['messages'][1]['content'])['instruction'], value['instruction'])
        self.assertEqual(settings, {})
        tool = SimpleNamespace(raise_for_status=lambda: None,
                               json=lambda: {'choices': [{'message': {'content': None, 'tool_calls': [{}]}}]})
        settings.update(endpoint='https://platform.test/v1', model='m', _meter=object())
        with patch('platform_endpoint.approved_endpoint', return_value=True), \
                patch('guduu_personal.billing.task_budget.ensure_dispatch'), \
                patch('guduu_personal.billing.usage_transport.post', return_value=tool):
            with self.assertRaises(ValueError):
                routines.generate(app, 'owner', {}, value, 'run', 1764504000)


if __name__ == '__main__':
    unittest.main()
