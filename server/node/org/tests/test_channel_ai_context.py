# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
import uuid
import json
import pytest
from sqlalchemy import select
from guduu_node_org.service import OrgError
from guduu_node_org.channel_ai_schema import contexts
from test_channel_ai_conversation import conversation, send
from workspace_fixtures import personal
from workspace_fixtures import direct
from test_workspace import linked


def read(f, level='project'):
    c, p, *_ = f
    return c.context.read('test-token', p[1], p[1], level)


def save(f, level='project', **patch):
    c, p, *_ = f
    old = read(f, level)
    data = dict(old['data'])
    data['roles'] = {a: n['role'] for a, n in data.pop('members').items()}
    data['skills'] = old['data']['members'].get(old['actor'], {}).get('skills', '') if level == 'project' else ''
    data.update(patch)
    return c.context.save('test-token', p[1], p[1], level, old['revision'], data)


def test_private_space_explicit_share_and_encryption(conversation):
    c, p, calls, _ = conversation
    doc = dict(id=uuid.uuid4().hex, title='Style reference', content='Synthetic private knowledge')
    save(conversation, 'space', rules='Use Traditional Chinese', documents=[doc])
    send(conversation)
    assert 'Synthetic private' not in str(calls[-1])
    save(conversation, inherit_rules=True, references=[doc['id']])
    send(conversation)
    assert 'Synthetic private knowledge' in calls[-1][-1].content
    assert 'Use Traditional Chinese' in calls[-1][-1].content
    assert len(calls[-1]) == 2  # old context not reused
    with c.engine.connect() as conn:
        assert 'Synthetic private' not in str(conn.execute(select(contexts.c.document)).all())
    p[3][0] = p[5][1]
    with pytest.raises(OrgError): read(conversation, 'space')
    project = read(conversation)
    assert project['choices'] == []
    assert project['effective']['knowledge'][0]['content'] == doc['content']
    with pytest.raises(OrgError): save(conversation, rules='Guest change')


def test_self_skills_manager_roles_membership_reset(conversation):
    c, p, *_ = conversation
    owner = read(conversation)['actor']
    p[3][0] = p[5][1]
    guest = read(conversation)['actor']
    c.context.save('test-token', p[1], p[1], 'project', '', {'skills': 'Python'}, 'skills')
    p[3][0] = p[5][0]
    result = save(conversation, roles={guest: 'Review tests'})
    assert result['data']['members'][guest]['assigned_by'] == owner
    assert result['data']['members'][guest]['skills'] == 'Python'
    p[2][4]['event_id'] = '$rejoined'
    assert guest not in read(conversation)['data']['members']
    assert not read(conversation)['effective']['members']


def test_conflict_and_inference_race(conversation):
    c, p, calls, _ = conversation
    save(conversation, rules='First')
    with pytest.raises(OrgError, match='TASK_CHANGED'):
        c.context.save('test-token', p[1], p[1], 'project', '', {'skills': 'x'}, 'skills')
    complete = c.models.provider().complete_with_tools
    def changed(messages, tools):
        save(conversation, rules='Changed during inference')
        return complete(messages, tools)
    c.models.provider = lambda *a: type('Provider', (), {'complete_with_tools': staticmethod(changed)})()
    assert send(conversation)['turns'][-1]['status'] == 'discarded'


def test_unshared_documents_not_listed_in_project(conversation):
    doc = dict(id=uuid.uuid4().hex, title='Secret', content='Do not share')
    save(conversation, 'space', documents=[doc])
    conversation[1][3][0] = conversation[1][5][1]
    assert read(conversation)['effective']['knowledge'] == []
    assert read(conversation)['choices'] == []


from test_channel_ai_execution import execution


def test_plan_freezes_rules_and_runner_receives_knowledge(execution):
    bridge, conversation, room, old_turn, sha, actor, calls = execution
    doc = dict(id=uuid.uuid4().hex, title='Acceptance guide', content='Include a testing checklist')
    save(conversation, documents=[doc], rules='Keep the document concise')
    with pytest.raises(OrgError, match='TASK_CHANGED'):
        bridge.confirm('test-token', room, room, old_turn, sha, actor)
    turn = send(conversation)['turns'][-1]['id']
    bridge.confirm('test-token', room, room, turn, sha, actor)
    bridge.advance('test-token', room, room, turn)
    assert 'Include a testing checklist' in str(calls)
    assert 'Keep the document concise' in str(calls)

from test_workspace_channel_task import task
from test_workspace_channel_archive import archive


def test_organization_space_is_shared_across_its_channels_only(task):
    from types import SimpleNamespace
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    from guduu_node_org.channel_ai_authority import ChannelAIAuthority
    from guduu_node_org.channel_ai_conversation import ChannelAIConversation
    from guduu_node_org.channel_ai_schema import install_schema
    tasks, channel, _, linked_data, _, _ = task
    c = ChannelAIConversation(ChannelAIAuthority(tasks), SimpleNamespace(), AESGCM(b'x' * 32), clock=lambda: 1800000000)
    install_schema(c.engine)
    room = linked_data[5]
    document = dict(id=uuid.uuid4().hex, title='Organization guide', content='Synthetic organization facts')
    payload = dict(rules='Organization preferences', documents=[document], references=[], inherit_rules=False, roles={}, skills='')
    c.context.save('test-token', room, channel, 'space', '', payload)
    project = c.context.read('test-token', room, channel, 'project')
    assert project['choices'] == [dict(id=document['id'], title=document['title'])]
    assert project['effective']['knowledge'] == []
    snap = c.authority.snapshot('test-token', room, channel)
    assert c.context.key(room, channel, snap, 'space') == (room, '')
    with pytest.raises(OrgError):
        c.context.read('test-token', '!other:node.test', channel, 'space')


def test_context_http_origin_and_platform_message_contract(conversation):
    from flask import Flask
    from types import SimpleNamespace
    from guduu_node_org.channel_ai_web import blueprint
    from guduu_contracts.ai_dialogue import validate_input
    c, p, calls, _ = conversation
    app = Flask(__name__)
    app.register_blueprint(blueprint(SimpleNamespace(conversation=c), {'https://app.test'}))
    client = app.test_client()
    path = '/organizations/api/v1/workspace/ai-context'
    query = dict(room_id=p[1], channel=p[1], level='space')
    assert client.get(path, query_string=query).status_code == 401
    headers = {'Authorization': 'Bearer test-token', 'Origin': 'https://evil.test'}
    assert client.get(path, query_string=query, headers=headers).status_code == 403
    headers['Origin'] = 'https://app.test'
    response = client.get(path, query_string=query, headers=headers)
    assert response.status_code == 200 and response.headers['Cache-Control'] == 'no-store'
    assert client.post(path, headers=headers, json={'unexpected': True}).status_code == 400
    save(conversation, rules='Rules survive the platform adapter', documents=[dict(id=uuid.uuid4().hex, title='Manual', content='Reference content')])
    send(conversation)
    source = validate_input(dict(version=2, turn_id=uuid.uuid4().hex,
        messages=[dict(role=m.role, content=m.content) for m in calls[-1][1:]]))
    assert 'Rules survive the platform adapter' in source['messages'][-1]['content']


def test_legacy_empty_context_remains_valid_only_until_settings_added(conversation):
    c, p, *_ = conversation
    snap = c.authority.snapshot('test-token', p[1], p[1])
    with c.engine.connect() as conn:
        assert c.context.matches(None, c.context.effective(conn, p[1], p[1], snap))
    save(conversation, rules='New rule')
    with c.engine.connect() as conn:
        assert not c.context.matches(None, c.context.effective(conn, p[1], p[1], snap))


def test_member_rules_are_readable_without_private_ai_settings(conversation):
    c, p, *_ = conversation
    private = dict(id=uuid.uuid4().hex, title='Private', content='Manager notes', visibility='private', ai_enabled=False)
    public = dict(id=uuid.uuid4().hex, title='Guide', content='Member guide', visibility='space', ai_enabled=True, category='Getting started')
    save(conversation, 'space', member_rules='Respect members', rules='AI preference', documents=[private, public])
    p[3][0] = p[5][1]
    view = read(conversation, 'welcome')
    assert view['data']['member_rules'] == 'Respect members'
    assert view['data']['rules'] == ''
    assert [d['title'] for d in view['data']['documents']] == ['Guide']
    with pytest.raises(OrgError): read(conversation, 'space')
    with pytest.raises(OrgError): c.context.save('test-token', p[1], p[1], 'welcome', view['revision'], {})


def test_member_rules_and_disabled_knowledge_never_enter_ai_prompt(conversation):
    c, p, calls, _ = conversation
    doc = dict(id=uuid.uuid4().hex, title='Disabled', content='Not for the AI', ai_enabled=False)
    save(conversation, 'space', member_rules='Human-only welcome', documents=[doc])
    save(conversation, inherit_rules=True, references=[doc['id']])
    send(conversation)
    assert 'Human-only welcome' not in str(calls[-1])
    assert 'Not for the AI' not in str(calls[-1])


def test_rule_discussion_is_separate_idempotent_and_member_accessible(conversation):
    c, p, *_ = conversation
    published = save(conversation, 'space', member_rules='Published member rules', rules='Private AI rule')
    post = published['rule_post']
    assert post['name'] and post['updated_at']
    p[3][0] = p[5][1]
    guest = c.context.read('test-token', p[1], p[1], 'welcome')
    assert not guest['data']['rules']
    body = dict(id=uuid.uuid4().hex, content='Could we clarify this?', version=post['version'])
    result = c.context.save('test-token', p[1], p[1], 'welcome', '', body, 'discuss')
    assert result['data']['member_rules'] == 'Published member rules'
    assert result['discussion'][0]['author'] == guest['actor']
    assert result['revision'] == published['revision']
    assert len(c.context.save('test-token', p[1], p[1], 'welcome', '', body, 'discuss')['discussion']) == 1
    with pytest.raises(OrgError):
        c.context.save('test-token', p[1], p[1], 'space', '', body, 'discuss')
    p[3][0] = p[5][0]
    edited = save(conversation, 'space', member_rules='Revised member rules')
    assert edited['rule_post']['version'] != post['version']
    assert len(edited['discussion']) == 1
    with pytest.raises(OrgError, match='TASK_CHANGED'):
        c.context.save('test-token', p[1], p[1], 'welcome', '', dict(body, id=uuid.uuid4().hex), 'discuss')
    with c.engine.connect() as conn:
        assert 'Could we clarify' not in str(c.context.effective(conn, p[1], p[1], c.authority.snapshot('test-token', p[1], p[1])))
        assert 'Could we clarify' not in str(conn.execute(select(contexts.c.document)).all())
