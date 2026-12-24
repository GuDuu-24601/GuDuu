# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
import json
import uuid
from types import SimpleNamespace
import pytest
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from sqlalchemy import select
from guduu_editions.interfaces import TurnResult
from guduu_node_org.channel_ai_conversation import ChannelAIConversation
from guduu_node_org.channel_ai_schema import install_schema, turns
from guduu_node_org.service import OrgError
from test_channel_ai_authority import authority
from workspace_fixtures import personal
from workspace_fixtures import direct
from test_workspace import linked


@pytest.fixture
def conversation(personal):
    auth = authority(personal)
    install_schema(auth.tasks.service.engine)
    calls = []
    def complete(messages, tools):
        calls.append(messages)
        assert tools == []
        return TurnResult(text=json.dumps(dict(reply='Synthetic answer', plan=None)))
    models = SimpleNamespace(settings=lambda *a: SimpleNamespace(weekly_usage=None), options=lambda *a: [dict(id='test-model', name='Synthetic model')],
        select=lambda *a: dict(revision='configuration-v1'),
        provider=lambda *a: SimpleNamespace(complete_with_tools=complete))
    clock = [1800000000]
    service = ChannelAIConversation(auth, models, AESGCM(b'a' * 32), clock=lambda: clock[0])
    return service, personal, calls, clock


def read(f):
    service, personal, *_ = f
    return service.read('test-token', personal[1], personal[1])


def send(f, **changes):
    service, personal, *_ = f
    args = dict(revision=read(f)['revision'], identity=uuid.uuid4().hex, text='Draft a proposal', model='test-model')
    args.update(changes)
    return service.send('test-token', personal[1], personal[1], **args)


def test_shared_with_current_members_but_separate_encrypted_storage(conversation):
    service, personal, calls, _ = conversation
    identity = uuid.uuid4().hex
    sent = send(conversation, identity=identity)
    assert sent['turns'][0]['result']['reply'] == 'Synthetic answer'
    assert send(conversation, identity=identity)['turns'] == sent['turns']
    assert len(calls) == 1
    personal[3][0] = personal[5][1]
    assert read(conversation)['turns'] == sent['turns']
    with pytest.raises(OrgError): send(conversation, identity=identity)
    with service.engine.connect() as conn:
        raw = conn.execute(select(turns.c.document)).scalar_one()
        assert 'Synthetic' not in raw and 'Draft' not in raw


def test_rejoining_member_cannot_receive_old_context_in_new_reply(conversation):
    _, personal, calls, _ = conversation
    send(conversation)
    personal[2][4]['event_id'] = '$new-membership'
    send(conversation, text='Another question')
    assert len(calls[-1]) == 2  # system + new question only
    personal[3][0] = personal[5][1]
    assert len(read(conversation)['turns']) == 1


def test_unknown_result_never_replayed_and_fresh_question_is_possible(conversation):
    service, _, calls, _ = conversation
    def fail(*args):
        calls.append(True)
        raise TimeoutError('do not disclose secret')
    service.models.provider = lambda *a: SimpleNamespace(complete_with_tools=fail)
    identity = uuid.uuid4().hex
    assert send(conversation, identity=identity)['turns'][0]['status'] == 'uncertain'
    assert send(conversation, identity=identity)['turns'][0]['result'] is None
    assert len(calls) == 1
    send(conversation, text='New question')
    assert len(calls) == 2


def test_membership_change_during_generation_discards_answer(conversation):
    service, personal, _, _ = conversation
    original = service.models.provider
    def provider(*args):
        def complete(*messages):
            value = original(*args).complete_with_tools(*messages)
            personal[2][3]['event_id'] = '$changed'
            return value
        return SimpleNamespace(complete_with_tools=complete)
    service.models.provider = provider
    assert send(conversation)['turns'] == []
    with service.engine.connect() as conn:
        assert conn.execute(select(turns.c.status)).scalar_one() == 'discarded'


def test_old_revision_and_in_flight_generation_cannot_start_duplicate_call(conversation):
    service, _, calls, _ = conversation
    original = service.models.provider
    def provider(*args):
        def complete(*messages):
            with pytest.raises(OrgError, match='CHANNEL_AI_BUSY'):
                send(conversation, text='Concurrent request')
            return original(*args).complete_with_tools(*messages)
        return SimpleNamespace(complete_with_tools=complete)
    service.models.provider = provider
    send(conversation)
    with pytest.raises(OrgError, match='TASK_CHANGED'):
        send(conversation, revision='')
    assert len(calls) == 1
