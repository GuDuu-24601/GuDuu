# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Regression cases for owner execution; no real model or network calls."""
import json
import uuid
from urllib.parse import unquote
from types import SimpleNamespace
import pytest
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from sqlalchemy import create_engine, select
from guduu_node_org.channel_ai_conversation import ChannelAIConversation
from guduu_node_org.channel_ai_reply_revision import ReplyRevisions
from guduu_node_org.channel_ai_schema import install_schema, turns, reply_revisions
from guduu_node_org.service import OrgError


@pytest.fixture
def revision_service(monkeypatch):
    engine = create_engine('sqlite://')
    install_schema(engine)
    snap = dict(actor='owner', fingerprint='binding', members={'owner': {'bindings': ['$member']}}, link='$create')
    tasks = SimpleNamespace(service=SimpleNamespace(engine=engine, namespace='test'),
        verifier=SimpleNamespace(server_name='example.test'),
        _scope=lambda table, room, channel: [table.c.namespace == 'test', table.c.server_name == 'example.test', table.c.room_id == room, table.c.channel == channel])
    authority = SimpleNamespace(tasks=tasks, snapshot=lambda *a, **k: dict(snap))
    calls = []
    def complete(*args):
        calls.append(args)
        return receipt('Revised answer')
    models = SimpleNamespace(options=lambda *a: [dict(id='model', name='Model')], select=lambda *a: dict(revision='one'),
        provider=lambda *a: SimpleNamespace(complete_with_tools=complete), settings=lambda *a: SimpleNamespace(weekly_usage=None))
    c = ChannelAIConversation(authority, models, AESGCM(b'a' * 32), clock=lambda: 1000)
    c.reply_generate = complete
    c.context = SimpleNamespace(effective=lambda *a: ('rules-v1', {}))
    monkeypatch.setattr('guduu_node_org.channel_ai_reply_revision.resolve',
        lambda *a: (dict(question='Original question', answer=dict(reply='Original answer', plan=None)), 'a' * 64))
    monkeypatch.setattr('guduu_node_org.channel_ai_reply_publish.current_matrix', lambda *a: (dict(reply='Original answer', plan=None), ''))
    return ReplyRevisions(c), calls, snap


def send(service, **changes):
    args = dict(token='token', room='!room', channel='!room', kind='matrix', event='$answer',
        identity=uuid.uuid4().hex, revision='', source_digest='a' * 64, text='Improve the answer', model='personal-main')
    args.update(changes)
    return service.send(**args)


def test_idempotent_revision_is_separate_from_main_answer(revision_service):
    service, calls, _ = revision_service
    identity = uuid.uuid4().hex
    first = send(service, identity=identity)
    second = send(service, identity=identity)
    assert first == second
    assert len(calls) == 1
    assert first['turns'][0]['result']['reply'] == 'Revised answer'
    with service.c.engine.connect() as conn:
        assert conn.execute(select(turns)).first() is None
        document = conn.execute(select(reply_revisions.c.document)).scalar_one()
        assert 'Revised answer' not in document
    service.read('token', '!room', '!room', 'matrix', '$answer')
    assert len(calls) == 1


def test_other_reply_has_no_revision_history(revision_service):
    service, _, _ = revision_service
    send(service)
    assert service.read('token', '!room', '!room', 'matrix', '$other')['turns'] == []


def test_late_membership_change_discards_model_result(revision_service):
    service, _, snap = revision_service
    def complete(*args):
        snap['fingerprint'] = 'changed'
        return receipt('Must not appear')
    service.c.reply_generate = complete
    result = send(service)
    assert result['turns'][0]['status'] == 'discarded'
    assert result['turns'][0]['result'] is None


def test_unknown_result_never_replays_same_request(revision_service):
    service, calls, _ = revision_service
    def fail(*args):
        calls.append(True)
        raise TimeoutError()
    service.c.reply_generate = fail
    identity = uuid.uuid4().hex
    assert send(service, identity=identity)['turns'][0]['status'] == 'uncertain'
    send(service, identity=identity)
    assert len(calls) == 1


def test_old_revision_cannot_overwrite_new_discussion(revision_service):
    service, calls, _ = revision_service
    send(service)
    with pytest.raises(OrgError):
        send(service)
    assert len(calls) == 1


def test_matrix_source_requires_registered_ai_and_original_requester():
    from guduu_node_org.channel_ai_reply_source import resolve
    events = {
        '$answer': dict(event_id='$answer', type='m.room.message', sender='@ai', content={
            'body': 'Original answer', 'm.relates_to': {'m.in_reply_to': {'event_id': '$question'}}}),
        '$question': dict(event_id='$question', type='m.room.message', sender='@owner', content={'body': 'Question'}),
    }
    verifier = SimpleNamespace(transport=lambda path, token: events[unquote(path.rsplit('/', 1)[1])],
        address=lambda sender: 'owner' if sender == '@owner' else None)
    conversation = SimpleNamespace(authority=SimpleNamespace(verifier=verifier),
        reply_directory=lambda *a: [dict(user_id='@ai')])
    source, digest = resolve(conversation, 'token', '!room', '!room', 'matrix', '$answer', {'actor': 'owner'})
    assert source['answer']['reply'] == 'Original answer' and len(digest) == 64
    with pytest.raises(OrgError):
        resolve(conversation, 'token', '!room', '!room', 'matrix', '$answer', {'actor': 'other'})
    conversation.reply_directory = lambda *a: [dict(user_id='@different-ai')]
    with pytest.raises(OrgError):
        resolve(conversation, 'token', '!room', '!room', 'matrix', '$answer', {'actor': 'owner'})


def test_explicit_task_publication_preserves_original_and_does_not_call_model(revision_service):
    import hashlib
    from sqlalchemy import insert
    from guduu_node_org.channel_ai_reply_publish import ReplyPublications
    service, calls, _ = revision_service
    c = service.c
    original = dict(reply='Original answer', plan=None)
    row = dict(**c.values('!room', '!room'), id=hashlib.sha256(b'$answer').hexdigest()[:32],
        sequence=1, actor='owner', binding='binding', audience='{}', status='succeeded',
        model='model', model_revision='one', created_at=1000)
    with c.engine.begin() as conn:
        conn.execute(insert(turns).values(**row, document=c.seal(row, dict(text='Question', result=original))))
    response = send(service, kind='task')
    proposal = response['turns'][-1]['id']
    publish = ReplyPublications(service)
    args = ('token', '!room', '!room', 'task', '$answer', proposal, proposal, 'a' * 64, '', '')
    publish.apply(*args)
    publish.apply(*args)
    assert len(calls) == 1
    with c.engine.connect() as conn:
        saved = c.open(conn.execute(select(turns)).mappings().one())
    assert saved['original_result'] == original
    assert saved['result']['reply'] == 'Revised answer'
    history = service.read('token', '!room', '!room', 'task', '$answer')
    assert len(history['publications']) == 1
    assert history['publications'][0]['status'] == 'succeeded'


def receipt(text):
    return dict(state='succeeded', text=json.dumps(dict(reply=text, plan=None)), model='personal-model',
        billing='reported', usage=dict(input_tokens=20, output_tokens=10, cached_input_tokens=0, total_tokens=30))


def test_personal_bridge_uses_requester_token_and_keeps_receipt(revision_service):
    service, calls, _ = revision_service
    service.c.models.provider = lambda *a: pytest.fail('Organization provider must not run')
    result = send(service)
    assert calls[0][0] == 'token'
    assert result['turns'][0]['billing'] == dict(owner='self', state='reported',
        model='personal-model', usage=receipt('')['usage'])


def test_organization_model_and_missing_bridge_fail_closed(revision_service):
    service, calls, _ = revision_service
    with pytest.raises(OrgError):
        send(service, model='model')
    service.c.reply_generate = None
    with pytest.raises(OrgError):
        send(service)
    assert calls == []


def test_invalid_answer_still_preserves_actual_usage(revision_service):
    service, _, _ = revision_service
    service.c.reply_generate = lambda *a: dict(receipt(''), text='invalid JSON')
    turn = send(service)['turns'][0]
    assert turn['status'] == 'uncertain'
    assert turn['billing']['usage']['total_tokens'] == 30


def test_revision_process_is_persisted_bound_to_round_and_read_only(revision_service):
    service, calls, _ = revision_service
    first = send(service)
    process = first['turns'][0]['process']
    assert [step['phase'] for step in process] == ['context_ready', 'generating', 'generated', 'checking', 'done']
    assert process[0]['sources'][0]['event'] == '$answer'
    assert process[2]['model'] == 'personal-model'
    assert '左側答案未自動更新' in process[-1]['outcome']
    second = send(service, revision=first['revision'], text='Another change')
    assert second['turns'][0]['process'] == process
    assert len(second['turns'][1]['process']) == 5
    assert service.read('token', '!room', '!room', 'matrix', '$other')['turns'] == []
    assert len(calls) == 2


def test_failed_revision_does_not_claim_generation_succeeded(revision_service):
    service, _, _ = revision_service
    service.c.reply_generate = lambda *a: dict(state='uncertain', text='', model='', billing='unknown', usage=None)
    process = send(service)['turns'][0]['process']
    assert [step['phase'] for step in process] == ['context_ready', 'generating', 'failed']
    assert '未自動重試' in process[-1]['outcome']
