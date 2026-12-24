# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
import json
from types import SimpleNamespace
import pytest
from guduu_editions.interfaces import TurnResult
from guduu_node_org.channel_ai_execution import ChannelAIExecution
from guduu_node_org.channel_ai_contract import digest
from guduu_node_org.personal_ai_tasks import PersonalAITasks
from guduu_node_org.personal_ai_schema import install_schema, table_map
from guduu_node_org.workspace_task_planner import WorkspaceTaskPlanner
from guduu_node_org.workspace_task_run import WorkspaceTaskRun
from guduu_node_org.service import OrgError
from test_channel_ai_conversation import conversation, send
from workspace_fixtures import personal
from workspace_fixtures import direct
from test_workspace import linked


@pytest.fixture
def execution(conversation):
    c, personal, _, _ = conversation
    plan = dict(goal='A short proposal', acceptance='One paragraph', summary='Write the proposal',
                steps=[dict(title='Draft', output='One paragraph')], questions=[])
    c.models.provider = lambda *a: SimpleNamespace(complete_with_tools=lambda *a:
        TurnResult(text=json.dumps(dict(reply='Here is the plan', plan=plan))))
    turn = send(conversation)['turns'][-1]
    tasks = PersonalAITasks(c.authority); install_schema(c.engine)
    calls = []
    def complete(*args):
        calls.append(args)
        return TurnResult(text=json.dumps(dict(title='Synthetic document', content='A real persisted test artifact.')))
    selection = dict(mode='platform', model='test-model', revision='a' * 32)
    settings = SimpleNamespace(document_selection=lambda *a: selection,
        document_provider=lambda *a: SimpleNamespace(complete_with_tools=complete),
        document_choice=lambda *a: None, planning_choice=lambda *a: None,
        planning_options=lambda *a: [dict(id='test-model', name='Test model')],
        _selected_row=lambda *a, **k: selection, metered=lambda conn, provider, *a, **k: provider)
    planner = WorkspaceTaskPlanner(tasks, settings); planner.table_map = table_map
    runner = WorkspaceTaskRun(planner); runner.table_map = table_map
    bridge = ChannelAIExecution(c, None, runner, personal_control=lambda *args: dict(state='active', revision=0, stopped_at=0))
    room = personal[1]
    actor = c.authority.snapshot('test-token', room, room)['actor']
    return bridge, conversation, room, turn['id'], digest(plan), actor, calls


def test_confirm_then_execute_uses_real_task_and_document_receipt(execution):
    bridge, _, room, turn, sha, actor, calls = execution
    prepared = bridge.confirm('test-token', room, room, turn, sha, actor)
    assert prepared['state'] == 'ready' and not calls
    with pytest.raises(OrgError): bridge.confirm('test-token', room, room, turn, sha, actor)
    result = bridge.advance('test-token', room, room, turn)
    assert result['state'] == 'delivered'
    artifact = result['run']['steps'][0]['artifact']
    assert artifact['content'] == 'A real persisted test artifact.' and artifact['sha256']
    assert len(calls) == 1
    with pytest.raises(OrgError): bridge.advance('test-token', room, room, turn)
    bridge.read('test-token', room, room, turn)
    assert len(calls) == 1


def test_new_plan_invalidates_old_confirmation(execution):
    bridge, conversation, room, turn, sha, actor, calls = execution
    bridge.confirm('test-token', room, room, turn, sha, actor)
    send(conversation, text='Change the plan')
    with pytest.raises(OrgError, match='TASK_CHANGED'):
        bridge.advance('test-token', room, room, turn)
    assert not calls


def test_invited_member_cannot_confirm_owner_plan(execution):
    bridge, conversation, room, turn, sha, actor, calls = execution
    conversation[1][3][0] = conversation[1][5][1]
    with pytest.raises(OrgError): bridge.confirm('test-token', room, room, turn, sha, actor)
    assert not calls


def test_chat_acceptance_and_revision_preserve_delivery_and_feed_actual_source(execution):
    bridge, conversation, room, turn, sha, actor, calls = execution
    bridge.confirm('test-token', room, room, turn, sha, actor)
    first = bridge.advance('test-token', room, room, turn)
    assert first['can_accept']
    accepted = bridge.accept('test-token', room, room, turn, first['task_revision'])
    assert accepted['state'] == 'accepted' and accepted['run'] == first['run']
    assert bridge.accept('test-token', room, room, turn, first['task_revision'])['state'] == 'accepted'
    from guduu_contracts.ai_dialogue import validate_input
    original = conversation[0].models.provider
    def checked_provider(*args):
        provider = original(*args)
        def complete(messages, tools):
            validate_input(dict(version=2, turn_id='a'*32,
                messages=[dict(role=m.role, content=m.content) for m in messages[1:]]))
            assert 'A real persisted test artifact.' in messages[-1].content
            return provider.complete_with_tools(messages, tools)
        return SimpleNamespace(complete_with_tools=complete)
    conversation[0].models.provider = checked_provider
    revised = send(conversation, text='Revise the opening to be shorter')['turns'][-1]
    assert revised['status'] == 'succeeded'
    bridge.confirm('test-token', room, room, revised['id'], sha, actor)
    result = bridge.advance('test-token', room, room, revised['id'])
    assert result['state'] == 'delivered'
    assert json.loads(calls[-1][0][-1].content)['previous'] == ['A real persisted test artifact.']
    assert bridge.read('test-token', room, room, turn)['run'] == first['run']
    with pytest.raises(OrgError, match='TASK_CHANGED'):
        bridge.accept('test-token', room, room, turn, first['task_revision'])
    assert bridge.accept('test-token', room, room, revised['id'], result['task_revision'])['state'] == 'accepted'
    assert len(calls) == 2


def test_stale_revision_cannot_cancel_or_accept_modified_task(execution):
    bridge, conversation, room, turn, sha, actor, calls = execution
    bridge.confirm('test-token', room, room, turn, sha, actor)
    first = bridge.advance('test-token', room, room, turn)
    revised = send(conversation, text='Make it shorter')['turns'][-1]
    import uuid
    bridge.personal_runner.tasks.change('test-token', room, room, 'reject', first['task_revision'], str(uuid.uuid4()), dict(note='Needs changes'))
    with pytest.raises(OrgError, match='CHANNEL_AI_TASK_EXISTS'):
        bridge.confirm('test-token', room, room, revised['id'], sha, actor)
    with pytest.raises(OrgError):
        bridge.accept('test-token', room, room, turn, first['task_revision'])
    assert len(calls) == 1


# Authored for the owner to run; not executed during implementation.
def test_stop_blocks_ready_execution_and_restore_does_not_resume(execution):
    bridge, _, room, turn, sha, actor, calls = execution
    bridge.confirm('test-token', room, room, turn, sha, actor)
    control = dict(state='ended', revision=1, stopped_at=bridge.conversation.clock())
    bridge.personal_control = lambda *args: control
    assert bridge.read('test-token', room, room, turn)['state'] == 'stopped'
    control['state'] = 'active'
    with pytest.raises(OrgError, match='TASK_EXECUTION_STOPPED'):
        bridge.advance('test-token', room, room, turn)
    assert not calls
    assert not bridge.read('test-token', room, room, turn)['can_continue']


def test_stop_during_model_preserves_receipt_without_submission(execution):
    bridge, _, room, turn, sha, actor, calls = execution
    bridge.confirm('test-token', room, room, turn, sha, actor)
    settings = bridge.personal_runner.planner.settings
    original = settings.document_provider
    def provider(*args):
        model = original(*args)
        def complete(*args):
            bridge.personal_control = lambda *args: dict(state='ended', revision=1, stopped_at=bridge.conversation.clock())
            assert bridge.read('test-token', room, room, turn)['state'] == 'stopping'
            return model.complete_with_tools(*args)
        return SimpleNamespace(complete_with_tools=complete)
    settings.document_provider = provider
    result = bridge.advance('test-token', room, room, turn)
    assert result['state'] == 'stopped' and not result['can_continue'] and not result['can_accept']
    assert result['run']['steps'][0]['artifact']['content'] == 'A real persisted test artifact.'
    assert len(calls) == 1


def test_unavailable_control_does_not_dispatch(execution):
    bridge, _, room, turn, sha, actor, calls = execution
    bridge.confirm('test-token', room, room, turn, sha, actor)
    def unavailable(*args):raise OrgError('TASK_CONTROL_UNAVAILABLE',503)
    bridge.personal_control = unavailable
    assert bridge.read('test-token', room, room, turn)['state'] == 'stop_unknown'
    with pytest.raises(OrgError, match='TASK_CONTROL_UNAVAILABLE'):
        bridge.advance('test-token', room, room, turn)
    assert not calls


@pytest.mark.parametrize('event,allowed', [
    ('propose', True), ('future_proposal', False), ('confirm', False),
    ('execute', False), ('cancel_original', False), ('stop_original', False),
])
def test_existing_execution_resumes_only_across_unconfirmed_older_proposals(execution, event, allowed):
    from sqlalchemy import update
    from guduu_node_org.channel_ai_schema import turns
    bridge, conversation, room, turn, sha, _, _ = execution
    c = bridge.conversation
    send(conversation, text='Offer another draft')
    with c.engine.begin() as conn:
        proposal = c.rows(conn, room, room)[-1]
        data = c.open(proposal)
        data['task_intent'] = 'execute' if event == 'execute' else 'plan'
        conn.execute(update(turns).where(turns.c.id == proposal['id']).values(document=c.seal(proposal, data)))
    if event in {'confirm', 'cancel_original', 'stop_original'}:
        send(conversation, text='Respond to proposal')
        with c.engine.begin() as conn:
            reply = c.rows(conn, room, room)[-1]
            data = c.open(reply)
            data.update(task_intent=event.split('_')[0], semantic_target=proposal['id'] if event == 'confirm' else turn,
                        result={'reply':'Decision', 'plan':None})
            conn.execute(update(turns).where(turns.c.id == reply['id']).values(document=c.seal(reply, data)))
    through = proposal['sequence'] if event == 'future_proposal' else proposal['sequence'] + 5
    with c.engine.connect() as conn:
        with pytest.raises(OrgError, match='TASK_CHANGED'):
            bridge.plan(conn, 'test-token', room, room, turn, sha)
        if allowed:
            assert bridge.plan(conn, 'test-token', room, room, turn, sha, resume_sequence=through)[1]['goal']
        else:
            with pytest.raises(OrgError, match='TASK_CHANGED'):
                bridge.plan(conn, 'test-token', room, room, turn, sha, resume_sequence=through)
