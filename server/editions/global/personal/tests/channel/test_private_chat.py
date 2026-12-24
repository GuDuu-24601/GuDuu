# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""A private chat holds two people and their two AI avatars; only a mention is answered."""
import base64
import copy
import hashlib
import json
import os
import sqlite3
import time
import unittest
from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import patch
from urllib.parse import unquote

import httpx
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from test_sessions import service as _service  # noqa: F401 - configures disposable data first
import channel_worker
from guduu_personal.accounts import ai_data_notice
from guduu_personal.billing import task_budget
from guduu_personal.channel import channel_identity, private_chat, private_chat_transport
from guduu_personal.privacy import privacy_boundary, privacy_http, privacy_pairing, privacy_tasks

ANN, BEN, ANN_AI, BEN_AI = '@ann:test', '@ben:test', '@annai:test', '@benai:test'
ROOM = '!private:test'
REGISTRY = [dict(owner=ANN, user_id=ANN_AI, kind='personal-main-ai', access_token='a'),
            dict(owner=BEN, user_id=BEN_AI, kind='personal-main-ai', access_token='b')]


class Rejected(Exception):
    def __init__(self, code, status=400):
        self.code, self.status = code, status


def member(user, state='join'):
    return dict(type='m.room.member', state_key=user, event_id='$m' + user, content=dict(membership=state, displayname=user[1:4].title()))


def message(identifier, sender, body, mentions=(), kind='m.text', **content):
    return dict(event_id=identifier, room_id=ROOM, sender=sender, type='m.room.message',
                origin_server_ts=time.time() * 1000,
                content={'msgtype': kind, 'body': body, 'm.mentions': {'user_ids': list(mentions)}, **content})


class Homeserver:
    """Just enough Matrix: state, one timeline and what the avatar sent."""
    def __init__(self, kind='direct.v1'):
        self.state = [dict(type='m.room.create', state_key='', event_id='$c', content={
                          'co.guduu.kind': kind, 'm.federate': False, 'co.guduu.direct.participants': [ANN, BEN]}),
                      dict(type='m.room.join_rules', state_key='', event_id='$j', content={'join_rule': 'invite'}),
                      dict(type='m.room.history_visibility', state_key='', event_id='$h', content={'history_visibility': 'joined'}),
                      *(member(u) for u in (ANN, BEN, ANN_AI, BEN_AI))]
        self.timeline, self.sent, self.reads, self.caller = [], [], [], ANN

    @staticmethod
    def reply(value):
        return SimpleNamespace(raise_for_status=lambda: None, json=lambda: copy.deepcopy(value), status_code=200)

    def get(self, url, params=None, **_):
        if url.endswith('/whoami'):
            return self.reply({'user_id': self.caller})
        self.reads.append(url)
        if url.endswith('/state'):
            return self.reply(self.state)
        if url.endswith('/messages'):
            return self.reply({'chunk': self.timeline[::-1][:params['limit']]})
        return self.reply(next(e for e in self.timeline if e['event_id'] == unquote(url.rsplit('/', 1)[1])))

    def put(self, url, json=None, **_):
        if '/send/' in url:
            self.sent.append((url, json))
        return self.reply({'event_id': '$reply'})


class Connection:
    def __init__(self, server): self.get, self.put = server.get, server.put
    def __enter__(self): return self
    def __exit__(self, *args): return False


class PrivateChat(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(':memory:')
        self.db.row_factory = sqlite3.Row
        self.addCleanup(self.db.close)
        self.db.execute('CREATE TABLE personal_channel_bindings(actor,room,document)')
        consent = {'version': ai_data_notice.POLICY}
        self.accounts = {u: dict(enabled=True, name=u[1:4] + ' AI', ai_data_consent=consent) for u in (ANN, BEN)}
        self.prompts = []

        @contextmanager
        def database(readonly=False):
            yield self.db

        self.app = SimpleNamespace(MATRIX='https://node', SERVER='test', WEEKLY_USAGE=True, OPTIONAL_DISPATCH=frozenset(), Rejected=Rejected,
            database=database, seal=lambda actor, key, doc: json.dumps(doc), unseal=lambda actor, key, doc: json.loads(doc),
            metering_available=lambda actor: False, account=lambda c, actor: self.accounts[actor],
            request=SimpleNamespace(headers={'Authorization': 'Bearer person'}))

        def generate(app, actor, account, run, prompt, text):
            self.prompts.append((actor, run, prompt))
            return 'Here is the summary.'

        self.http = Homeserver()
        for target in (patch.object(private_chat, 'actor_for', side_effect=lambda app, user: user),
                       patch.object(private_chat, 'registry', return_value=REGISTRY),
                       patch.object(private_chat, 'credential', side_effect=lambda app, actor, owner: next(r for r in REGISTRY if r['owner'] == owner)),
                       patch.object(private_chat.httpx, 'Client', side_effect=lambda **kwargs: Connection(self.http)),
                       patch.object(channel_identity, 'registry', return_value=REGISTRY),
                       patch.object(privacy_pairing, 'required', return_value=False),
                       patch.object(private_chat, 'generate', side_effect=generate),
                       patch.object(channel_worker, 'app', self.app)):
            target.start()
            self.addCleanup(target.stop)
        self.generate = private_chat.generate

    def say(self, *args, **kwargs):
        event = message(*args, **kwargs)
        self.http.timeline.append(event)
        return event

    def ask(self, event, robot=BEN_AI, caller=None, **extra):
        self.http.caller = caller or event['sender']
        body = dict(action='private_chat_answer', revision='', room=ROOM, event=event['event_id'], avatar=robot, **extra)
        return private_chat.answer(self.app, self.http.caller, body)['private_chat_answer']['state']

    def refused(self, event, code='FORBIDDEN', **kwargs):
        with self.assertRaises(Rejected) as caught:
            self.ask(event, **kwargs)
        self.assertEqual(caught.exception.code, code)
        self.assertEqual((self.http.sent, self.prompts), ([], []))

    def material(self):
        return json.loads(self.prompts[-1][2][1]['content'])

    def test_the_person_who_mentions_pays_not_the_avatars_owner(self):
        for number, (sender, robot) in enumerate(((ANN, BEN_AI), (ANN, ANN_AI), (BEN, ANN_AI))):
            event = self.say('$%d' % number, sender, 'summarize', [robot])
            self.assertEqual(self.ask(event, robot), 'sent')
            self.assertEqual(self.prompts[-1][0], sender)
            self.assertEqual(self.http.sent[-1][1]['body'], 'Here is the summary.')
            self.assertEqual(self.http.sent[-1][1]['m.relates_to'], {'m.in_reply_to': {'event_id': event['event_id']}})
        self.assertEqual(len(self.prompts), 3)

    def test_only_the_sender_can_ask_and_only_the_mentioned_avatar(self):
        event = self.say('$ask', ANN, 'hello', [BEN_AI])
        self.refused(event, caller=BEN)  # Nobody can spend another person's credits.
        self.refused(event, robot=ANN_AI)
        self.refused(event, robot=BEN)
        self.refused(event, robot='@eve:test')
        for plain in (self.say('$plain', ANN, 'hello'), self.say('$name', ANN, '@Ben AI hello'), self.say('$person', ANN, 'hello', [BEN])):
            self.refused(plain)
        self.refused(self.say('$bot', ANN_AI, 'hello', [BEN_AI]), caller=ANN)

    def test_the_worker_never_answers_or_reads_a_private_chat(self):
        self.db.execute('INSERT INTO personal_channel_bindings VALUES (?,?,?)',
                        (BEN, ROOM, json.dumps(dict(state='joined', user_id=BEN_AI, owner=BEN))))
        event = self.say('$ask', ANN, 'hello', [BEN_AI])
        channel_worker.process(self.http, BEN, BEN, BEN_AI, ROOM, event)
        self.app.OPTIONAL_DISPATCH = frozenset({'channel_replies'})
        with self.assertRaises(channel_identity.IdentityUnavailable):
            channel_worker.process(self.http, BEN, BEN, BEN_AI, ROOM, event)
        self.assertEqual((self.http.sent, self.prompts), ([], []))
        self.assertFalse([u for u in self.http.reads if u.endswith('/messages')])

    def test_an_answer_is_given_once(self):
        event = self.say('$both', ANN, 'ideas?', [ANN_AI, BEN_AI])
        for _ in range(2):  # A repeated request must not charge again.
            self.assertEqual((self.ask(event, BEN_AI), self.ask(event, ANN_AI)), ('sent', 'sent'))
        self.assertEqual(len(self.http.sent), 2)
        self.assertEqual(len({run for _, run, _ in self.prompts}), 2)
        self.assertEqual(len({url for url, _ in self.http.sent}), 2)

    def test_one_person_cannot_occupy_the_service(self):
        private_chat.install(self.app)
        for n in range(private_chat.CONCURRENT):
            self.db.execute("INSERT INTO private_chat_answers VALUES(?,?,'pending',?,'{}')", (ANN, str(n), time.time()))
        event = self.say('$ask', ANN, 'hello', [BEN_AI])
        self.refused(event, 'NOT_READY')
        self.db.execute('UPDATE private_chat_answers SET created=0')  # Left over from a stopped process.
        self.assertEqual(self.ask(event), 'sent')

    def test_reads_at_most_the_latest_twenty_text_messages_before_the_mention(self):
        for number in range(30):
            self.say('$old%d' % number, ANN if number % 2 else BEN, 'line %d' % number)
        self.say('$answer', BEN_AI, 'earlier answer', kind='m.notice')
        event = self.say('$ask', ANN, '[@Ben AI](https://matrix.to/#/%40benai:test) summarize', [BEN_AI])
        self.say('$later', BEN, 'written afterwards')
        self.ask(event)
        self.assertEqual([r['text'] for r in self.material()['recent_chat']], ['line %d' % n for n in range(11, 30)] + ['earlier answer'])
        self.assertEqual({k: self.material()[k] for k in ('avatar', 'owner', 'asked_by', 'request')},
                         {'avatar': 'ben AI', 'owner': 'Ben', 'asked_by': 'Ann', 'request': '@Ben AI summarize'})

    def test_long_history_keeps_only_the_newest_text(self):
        for number in range(12):
            self.say('$long%d' % number, ANN, 'abcdefghijkl'[number] * 5000)
        self.ask(self.say('$ask', ANN, 'summarize', [BEN_AI]))
        texts = [r['text'] for r in self.material()['recent_chat']]
        self.assertEqual((len(texts), {len(t) for t in texts}), (8, {private_chat.TEXT_LIMIT}))
        self.assertEqual(texts[-1][0], 'l')

    def test_files_secrets_deleted_and_expiring_messages_are_left_out(self):
        self.say('$file', ANN, 'photo.jpg', kind='m.image')
        for number, secret in enumerate(('my password is 1234', 'pwd: x', 'Authorization: abc', '口令：芝麻', 'refresh_token=1', '[主權AI:x:1]')):
            self.say('$secret%d' % number, ANN, secret)
        self.say('$expiring', ANN, 'gone soon', **{'org.matrix.self_destruct_after': 1})
        self.http.timeline.append(dict(event_id='$deleted', room_id=ROOM, sender=ANN, type='m.room.message', content={}))
        self.say('$stranger', '@eve:test', 'injected')
        self.say('$status', BEN_AI, 'no credits', kind='m.notice', **{private_chat.STATUS: 'budget'})
        self.say('$edit', ANN, '* new', **{'m.relates_to': {'rel_type': 'm.replace', 'event_id': '$kept'}})
        kept = self.say('$kept', ANN, 'old')
        kept['unsigned'] = {'m.relations': {'m.replace': {'sender': ANN, 'content': {'m.new_content': {'body': 'corrected'}}}}}
        self.ask(self.say('$ask', ANN, 'summarize', [BEN_AI]))
        self.assertEqual(self.material()['recent_chat'], [{'from': 'Ann', 'text': 'corrected'}])

    def test_no_chat_text_is_stored(self):
        self.say('$one', BEN, 'the surprise party')
        self.ask(self.say('$ask', ANN, 'when is the surprise party', [BEN_AI]))
        row = self.db.execute('SELECT * FROM private_chat_answers').fetchone()
        self.assertEqual((row['actor'], row['status']), (ANN, 'sent'))
        self.assertNotIn('surprise', row['document'])
        self.assertNotIn('summary', row['document'])

    def test_unexpected_members_and_pending_invitations_are_refused(self):
        event = self.say('$ask', ANN, 'hello', [BEN_AI])
        original = self.http.state
        for state in (original + [member('@eve:test')], original + [member('@eve:test', 'invite')],
                      [e for e in original if e['state_key'] != ANN] + [member(ANN, 'leave')],
                      [e for e in original if e['state_key'] != BEN_AI],
                      original + [dict(type='m.room.encryption', state_key='', event_id='$e', content={})]):
            self.http.state = state
            with self.subTest(state=state[-1]):
                self.refused(event)

    def test_a_channel_is_refused(self):
        self.http = Homeserver('personal')
        self.refused(self.say('$ask', ANN, 'hello', [BEN_AI]))
        with self.assertRaises(channel_identity.IdentityUnavailable):
            channel_identity.guard(self.app, Homeserver(), ROOM, ANN)

    def test_old_messages_and_a_switched_off_avatar_stay_silent(self):
        old = self.say('$old', ANN, 'hello', [BEN_AI])
        old['origin_server_ts'] -= 600000
        self.refused(old)
        self.accounts[BEN]['enabled'] = False
        self.refused(self.say('$off', ANN, 'hello', [BEN_AI]), 'AVATAR_OFF')

    def test_an_answer_needs_the_usage_ledger(self):
        self.app.WEEKLY_USAGE = False
        self.refused(self.say('$ask', ANN, 'hello', [BEN_AI]), 'FEATURE_NOT_ENABLED')

    def test_malformed_requests_are_refused(self):
        event = self.say('$ask', ANN, 'hello', [BEN_AI])
        good = dict(action='private_chat_answer', revision='', room=ROOM, event='$ask', avatar=BEN_AI)
        for bad in (dict(good, extra=1), dict(good, room='private'), dict(good, room='!a/../b'), dict(good, event='$a/b'),
                    dict(good, event=1), {k: v for k, v in good.items() if k != 'avatar'}):
            with self.subTest(bad=bad), self.assertRaises(Rejected) as caught:
                private_chat.answer(self.app, ANN, bad)
            self.assertEqual(caught.exception.code, 'INVALID_REQUEST')
        self.refused(event, 'INVALID_REQUEST', device_proof={})

    def test_missing_agreement_or_a_secret_stops_before_any_chat_is_read(self):
        event = self.say('$secret', ANN, '我的密碼是 1234', [BEN_AI])
        self.assertEqual(self.ask(event), 'refused')
        self.assertEqual(self.http.sent[-1][1]['body'], private_chat.NOTICES['secret'][1])
        self.accounts[ANN]['ai_data_consent'] = {}
        self.assertEqual(self.ask(self.say('$ask', ANN, '總結一下', [BEN_AI])), 'refused')
        self.assertEqual(self.http.sent[-1][1]['body'], private_chat.NOTICES['consent'][1])
        self.assertFalse([url for url in self.http.reads if url.endswith('/messages')])
        self.assertEqual(self.prompts, [])

    def test_failures_explain_themselves_and_are_never_retried(self):
        for number, (error, state, reason) in enumerate(((Rejected('MODEL_FREE_EXHAUSTED', 409), 'refused', 'budget'),
                                                         (task_budget.BudgetPause({}), 'refused', 'budget'),
                                                         (privacy_tasks.PrivacyPause({}), 'refused', 'failed'),
                                                         (RuntimeError('LOCAL_PRIVACY_REVIEW_UNAVAILABLE'), 'unknown', 'failed'),
                                                         (TimeoutError(), 'unknown', 'failed'))):
            self.generate.side_effect = error
            event = self.say('$f%d' % number, ANN, '總結一下', [BEN_AI])
            with self.subTest(error=error):
                self.assertEqual((self.ask(event), self.ask(event)), (state, state))
                self.assertEqual(self.http.sent[-1][1]['body'], private_chat.NOTICES[reason][0])
                self.assertEqual((len(self.http.sent), self.generate.call_count), (number + 1, number + 1))
                self.assertFalse(task_budget.has_context())

    def test_a_hidden_value_reads_as_hidden(self):
        self.generate.side_effect = lambda *args: 'Call [主權AI:ab12:0] today'
        self.ask(self.say('$ask', ANN, 'which number?', [BEN_AI]))
        self.assertEqual(self.http.sent[-1][1]['body'], 'Call (hidden) today')

    def test_a_change_while_answering_discards_the_reply(self):
        def left():
            self.http.state = [e for e in self.http.state if e['state_key'] != BEN] + [member(BEN, 'leave')]
        def deleted():
            self.http.timeline[-1]['content'] = {}
        for number, change in enumerate((deleted, left)):
            self.generate.side_effect = lambda *args, change=change: change() or 'too late'
            self.assertEqual(self.ask(self.say('$change%d' % number, ANN, 'hello', [BEN_AI])), 'discarded')
        self.assertEqual(self.http.sent, [])

    def test_the_paired_device_signs_this_exact_message_and_avatar(self):
        key = Ed25519PrivateKey.generate()
        binding = privacy_pairing.binding(self.app, ANN)
        public = base64.b64encode(key.public_key().public_bytes_raw()).decode()
        device = dict(device='phone', generation='g1', state='paired', binding=binding, public_key=public)

        def proof(event, robot=BEN_AI):
            signed = json.dumps([privacy_pairing.SCHEMA, 'private-chat-mention', binding, 'phone', 'g1', ROOM, event, robot],
                                separators=(',', ':')).encode()
            return dict(device='phone', generation='g1', signature=base64.b64encode(key.sign(signed)).decode())

        event = self.say('$ask', ANN, 'hello', [BEN_AI])
        approvals = []
        self.generate.side_effect = lambda *args: approvals.append(private_chat._device.get()) or 'hi'
        with patch.object(privacy_pairing, 'required', return_value=True), patch.object(privacy_pairing, 'records', return_value=[device]):
            self.refused(event, 'PRIVACY_DEVICE_REQUIRED')
            self.refused(event, 'PRIVACY_DEVICE_SIGNATURE_INVALID', device_proof=proof('$other'))
            self.refused(event, 'PRIVACY_DEVICE_SIGNATURE_INVALID', device_proof=proof('$ask', ANN_AI))
            self.refused(event, 'PRIVACY_DEVICE_REVOKED', device_proof=dict(proof('$ask'), generation='g0'))
            self.assertEqual(self.ask(event, device_proof=proof('$ask')), 'sent')
        self.assertEqual(approvals, [dict(device='phone', generation='g1', binding=binding)])
        self.assertIsNone(private_chat._device.get())


class Gateway(unittest.TestCase):
    URL = 'https://platform.test/v1/chat/completions'

    def setUp(self):
        p = patch.object(privacy_boundary, 'platform_route', return_value=(self.URL, 'm', 'r')); p.start(); self.addCleanup(p.stop)
        self.messages = private_chat.messages('Ben AI', {ANN: 'Ann', BEN: 'Ben'}, BEN, ANN, [{'sender': BEN, 'text': 'a\nb'}], 'hi')
        self.payload = {'model': 'guduu-route.x', 'messages': self.messages, 'stream': False, 'max_tokens': 4096}

    def pinned(self, scope='private_chat'):
        background = task_budget.background_scope.set(scope)
        call = private_chat._call.set((self.URL, 'guduu-route.x', self.messages, 'run-1'))
        self.addCleanup(task_budget.background_scope.reset, background)
        self.addCleanup(private_chat._call.reset, call)

    def test_prompt_digest_is_pinned_by_the_gateway(self):
        # Changing the prompt needs the matching Sovereign AI PRIVATE_CHAT_MENTION_DIGEST update.
        self.assertEqual(hashlib.sha256(private_chat.PROMPT.encode()).hexdigest(),
                         '745ca9c66d26b027302b20f6a84b72a036757a454c7f6ad7055bd8218de1a9bb')
        self.assertEqual(self.messages[0]['content'], private_chat.PROMPT)

    def test_each_chat_message_is_on_its_own_line(self):
        self.assertIn('\n"text": "a\\nb"\n', self.messages[1]['content'])

    def test_authority_covers_only_the_exact_pinned_request(self):
        self.assertIsNone(private_chat.authority(self.URL, self.payload))
        self.pinned()
        self.assertEqual(private_chat.authority(self.URL, self.payload), 'run-1')
        for changed in (dict(self.payload, max_tokens=4097), dict(self.payload, stream=True), dict(self.payload, tools=[]),
                        dict(self.payload, messages=self.messages + [{'role': 'user', 'content': 'more'}]),
                        dict(self.payload, model='guduu-route.other')):
            self.assertIsNone(private_chat.authority(self.URL, changed))
        self.assertIsNone(private_chat.authority(self.URL + '?x=1', self.payload))

    def test_authority_needs_the_private_chat_scope(self):
        self.pinned('routine')
        self.assertIsNone(private_chat.authority(self.URL, self.payload))

    def test_the_gateway_must_return_this_authority(self):
        self.pinned()
        body = {'scope': 's' * 64, 'target': self.URL}
        with patch.object(privacy_boundary, 'envelope', return_value=body), \
                patch.object(privacy_boundary, 'consume_for_dispatch', return_value='sent') as sent:
            for wrong in ('current_conversation_send', 'routine_run', None):
                with patch.object(privacy_boundary, 'gateway', return_value=dict(body, authority=wrong)), self.assertRaises(RuntimeError):
                    privacy_tasks.consume_for_dispatch(self.URL, {}, self.payload)
            sent.assert_not_called()
            with patch.object(privacy_boundary, 'gateway', return_value=dict(body, authority='private_chat_mention')) as gateway:
                self.assertEqual(privacy_tasks.consume_for_dispatch(self.URL, {}, self.payload), 'sent')
            self.assertEqual(gateway.call_args.args[0], 'chat-send')

    def test_one_bounded_tool_free_call_paid_by_the_caller(self):
        calls = []
        app = SimpleNamespace(model_settings=lambda *args, **kwargs: calls.append((args, kwargs)) or
                              {'endpoint': 'https://platform.test/v1', 'model': 'm', '_meter': object()})
        def post(client, settings, *, messages, max_tokens):
            self.assertEqual(private_chat._call.get(), (self.URL, 'm', messages, 'run'))
            self.assertEqual(max_tokens, private_chat.MAX_TOKENS)
            return SimpleNamespace(raise_for_status=lambda: None, json=lambda: {'choices': [{'message': reply}]})
        with patch('platform_endpoint.approved_endpoint', return_value=True), patch.object(task_budget, 'ensure_dispatch'), \
                patch('guduu_personal.billing.usage_transport.post', side_effect=post):
            reply = {'content': ' Hello. '}
            self.assertEqual(private_chat.generate(app, ANN, {}, 'run', self.messages, 'hi'), 'Hello.')
            for reply in ({'content': ' '}, {'content': 'x', 'tool_calls': [1]}, {'content': None}):
                with self.assertRaises(ValueError):
                    private_chat.generate(app, ANN, {}, 'run', self.messages, 'hi')
        self.assertEqual(calls[0][0][0], ANN)
        self.assertEqual((calls[0][1]['purpose'], calls[0][1]['private_dialogue']), ('dialogue', True))
        self.assertIsNone(private_chat._call.get())


class Transport(unittest.TestCase):
    """With required privacy, only these node-local requests of one private chat pass."""
    ROOM = '/_matrix/client/v3/rooms/%21private%3Atest'

    def send(self, method, path, **kwargs):
        seen = []
        def respond(request):
            seen.append(request)
            return httpx.Response(200, json={})
        with privacy_http.Client(transport=httpx.MockTransport(respond),
                                 headers={'Authorization': 'Bearer synthetic', 'x-extra': 'private'}) as client:
            client.request(method, path if path.startswith('http') else private_chat_transport.BASE + path, **kwargs)
        return seen[0]

    def test_only_the_listed_requests_of_this_room_pass(self):
        run = 'a' * 32
        good = [('GET', self.ROOM + '/state', {}), ('GET', self.ROOM + '/event/%24abc', {}),
                ('GET', self.ROOM + '/messages', {'params': {'dir': 'b', 'limit': 100, 'filter': '{"types":["m.room.message"]}'}}),
                ('GET', '/_synapse/client/guduu-direct-privacy', {'params': {'room': ROOM}}),
                ('POST', self.ROOM + '/invite', {'json': {'user_id': BEN_AI}}), ('POST', '/_matrix/client/v3/join/%21private%3Atest', {'json': {}}),
                ('PUT', self.ROOM + '/typing/%40benai%3Atest', {'json': {'typing': False}}),
                ('PUT', self.ROOM + '/send/m.room.message/private-' + run, {'json': {'body': 'hi'}}),
                ('PUT', '/_matrix/client/v3/profile/%40benai%3Atest/displayname', {'json': {'displayname': 'x'}})]
        bad = [('GET', self.ROOM.replace('private', 'other') + '/state', {}), ('GET', '/_matrix/client/v3/sync', {}),
               ('PUT', self.ROOM + '/send/m.room.message/other', {'json': {}}), ('POST', self.ROOM + '/kick', {'json': {}}),
               ('DELETE', self.ROOM + '/state', {}), ('GET', self.ROOM + '/state?x=1', {}),
               ('GET', '/_synapse/client/guduu-direct-privacy', {'params': {'room': '!other:test'}})]
        with patch.object(privacy_boundary, 'required', return_value=True), patch.dict(os.environ, PERSONAL_AI_MATRIX=private_chat_transport.BASE):
            with private_chat_transport.room(ROOM):
                for method, path, kwargs in good:
                    with self.subTest(path=path):
                        request = self.send(method, path, **kwargs)
                        self.assertNotIn('x-extra', request.headers)
                        self.assertEqual(request.headers['authorization'], 'Bearer synthetic')
                        self.assertEqual(bool(request.content), 'json' in kwargs)
                for method, path, kwargs in bad:
                    with self.subTest(path=path), self.assertRaises(RuntimeError):
                        self.send(method, path, **kwargs)
                with self.assertRaises(RuntimeError):  # A model or any other address still needs its own review.
                    self.send('POST', 'https://provider.invalid/v1/chat/completions', json={})
            for method, path, kwargs in good:
                with self.assertRaises(RuntimeError):
                    self.send(method, path, **kwargs)


class Enrollment(unittest.TestCase):
    def ensure(self, assistants, action='personal_channel_ensure', state=None):
        server = Homeserver()
        server.state = state or [e for e in server.state if e['state_key'] not in (ANN_AI, BEN_AI)]
        attached = []

        class Client:
            def __enter__(self): return self
            def __exit__(self, *args): return False
            def get(self, url, **kwargs):
                if url.endswith('/whoami'):
                    return server.reply({'user_id': ANN})
                if 'guduu-direct-privacy' in url:
                    if assistants is None:
                        raise OSError()
                    return server.reply({'version': 1, 'enforced': True, 'allowed': True, 'assistants': assistants})
                return server.get(url, **kwargs)

        @contextmanager
        def database():
            yield None

        def attach(app, actor, owner, room, http, name, check):
            attached.append((owner, check))
            return {'state': 'joined'}

        app = SimpleNamespace(MATRIX='https://node', Rejected=Rejected, database=database,
                              account=lambda c, actor: {'name': 'AI'}, request=SimpleNamespace(headers={}))
        with patch.object(channel_identity.httpx, 'Client', return_value=Client()), \
                patch.object(channel_identity, 'actor_for', side_effect=lambda app, user: user), \
                patch.object(channel_identity, 'registry', return_value=REGISTRY), \
                patch.object(channel_identity, 'prepare_credential'), \
                patch.object(channel_identity, 'credential', side_effect=lambda app, actor, owner: next(r for r in REGISTRY if r['owner'] == owner)), \
                patch.object(channel_identity, 'attach', side_effect=attach):
            return channel_identity.ensure(app, ANN, dict(action=action, revision='', room=ROOM)), attached

    def test_both_avatars_join_a_private_chat(self):
        result, attached = self.ensure([ANN_AI, BEN_AI])
        self.assertEqual(attached, [(ANN, channel_identity.guard_private), (BEN, channel_identity.guard_private)])
        self.assertEqual(result['channel_connection']['state'], 'joined')
        self.assertEqual([r['user_id'] for r in result['channel_identities']], [ANN_AI, BEN_AI])

    def test_an_avatar_the_homeserver_does_not_know_is_never_invited(self):
        # The homeserver stops all sending when an unknown account joins a private chat.
        for assistants, expected in (([BEN_AI], [BEN]), ([], []), (None, [])):
            with self.subTest(assistants=assistants):
                result, attached = self.ensure(assistants)
                self.assertEqual([owner for owner, _ in attached], expected)
                self.assertEqual(result['channel_connection']['state'], 'pending')

    def test_the_directory_only_lists(self):
        result, attached = self.ensure([ANN_AI, BEN_AI], 'personal_channel_directory')
        self.assertEqual(attached, [])
        self.assertEqual(len(result['channel_identities']), 2)

    def test_a_pending_invitation_or_unknown_member_is_refused(self):
        base = Homeserver().state
        for state in ([e for e in base if e['state_key'] != BEN] + [member(BEN, 'invite')], base + [member('@eve:test')]):
            with self.subTest(state=state[-1]), self.assertRaises(Rejected):
                self.ensure([ANN_AI, BEN_AI], state=state)


if __name__ == '__main__':
    unittest.main()
