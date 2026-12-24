# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
import copy
import uuid
from concurrent.futures import ThreadPoolExecutor
import pytest
from sqlalchemy import select
from guduu_node_org import schema
from guduu_node_org.service import OrgError
from guduu_node_org.workspace_channel_task import WorkspaceChannelTasks
from test_workspace import linked
from test_workspace_channel_archive import archive


@pytest.fixture
def task(archive):
    _, channel, child, _, _, linked, client = archive
    linked[3][0].append(channel)
    tasks = WorkspaceChannelTasks(linked[0])
    definition = {'goal': 'Inspect equipment', 'acceptance': 'Signed inspection report',
                  'owner': linked[6][1].subject, 'reviewer': linked[6][2].subject}
    return tasks, channel, child, linked, client, definition


def change(task, action, note='', revision=None, request_id=None):
    tasks, channel, _, linked, _, definition = task
    if revision is None:
        current = tasks.read('test-token', linked[5], channel)['task']
        revision = current['revision'] if current else ''
    return tasks.change('test-token', linked[5], channel, action, revision, request_id or str(uuid.uuid4()),
                        definition if action == 'create' else {'note': note})


def test_full_lifecycle_with_independent_review_and_reopen(task):
    tasks, channel, child, linked, _, definition = task
    assert tasks.read('test-token', linked[5], channel)['task'] is None
    result = change(task, 'create')
    assert result['task']['status'] == 'draft' and result['runner_status'] == 'not_connected'
    change(task, 'start'); change(task, 'block', 'Waiting for access'); change(task, 'resume')
    result = change(task, 'submit', 'Report A')
    assert result['task']['delivery'] == 'Report A' and result['allowed_actions'] == ['cancel']
    with pytest.raises(OrgError, match='FORBIDDEN'): change(task, 'approve')
    linked[2][0] = linked[4](definition['reviewer'])
    change(task, 'reject', 'Add photos')
    linked[2][0] = linked[4](definition['owner'])
    change(task, 'submit', 'Report B with photos')
    linked[2][0] = linked[4](definition['reviewer'])
    change(task, 'approve')
    with pytest.raises(OrgError): change(task, 'archive')
    linked[2][0] = linked[4](definition['owner'])
    change(task, 'archive')
    result = change(task, 'reopen', 'Inspect again after repairs')
    assert result['task']['status'] == 'draft' and result['task']['delivery'] == ''
    assert any(h['note'] == 'Report A' for h in result['history'])
    assert any(h['note'] == 'Report B with photos' for h in result['history'])
    assert len(result['history']) == 10
    # Lifecycle writes must not mutate messaging, members or power levels.
    assert child[2]['content']['events']['m.reaction'] == 0


@pytest.mark.parametrize('case', ['not_joined', 'wrong_owner', 'unlinked', 'left_channel', 'left_org', 'space', 'other_parent'])
def test_scope_denies_reads_and_writes(task, case):
    tasks, channel, child, linked, _, _ = task
    change(task, 'create')
    if case == 'not_joined': linked[3][0].remove(channel)
    if case == 'wrong_owner': child[0]['content']['co.guduu.organization'] = '!other:node.test'
    if case == 'unlinked': linked[1][-1]['content'] = {}
    if case == 'left_channel': child[3]['content']['membership'] = 'leave'
    if case == 'left_org': linked[1][3]['content']['membership'] = 'leave'
    if case == 'space': child[0]['content']['type'] = 'm.space'
    if case == 'other_parent': child.append({'type': 'm.space.parent', 'state_key': '!other:node.test', 'event_id': '$other', 'content': {'via': ['node.test']}})
    with pytest.raises(OrgError): tasks.read('test-token', linked[5], channel)
    with pytest.raises(OrgError): change(task, 'start', revision='a' * 32)
    with tasks.service.engine.connect() as conn:
        assert conn.execute(select(schema.workspace_channel_task.c.status)).scalar_one() == 'draft'


def test_returning_member_does_not_regain_old_assignment(task):
    _, _, child, linked, _, definition = task
    change(task, 'create'); change(task, 'start'); change(task, 'submit', 'Report')
    child[4]['event_id'] = '$rejoined'
    linked[2][0] = linked[4](definition['reviewer'])
    with pytest.raises(OrgError, match='FORBIDDEN'): change(task, 'approve')


def test_non_manager_cannot_create_and_ai_cannot_review(task):
    _, _, _, linked, _, definition = task
    linked[2][0] = linked[4](definition['reviewer'])
    with pytest.raises(OrgError, match='FORBIDDEN'): change(task, 'create')
    linked[2][0] = linked[4](definition['owner'])
    definition['reviewer'] = linked[6][4]
    with pytest.raises(OrgError, match='TASK_MEMBER_REQUIRED'): change(task, 'create')
    definition['reviewer'] = definition['owner']
    with pytest.raises(OrgError, match='TASK_INDEPENDENT_REVIEWER'): change(task, 'create')


def test_idempotent_retry_and_request_id_reuse(task):
    tasks, channel, _, linked, _, _ = task
    request_id = str(uuid.uuid4())
    result = change(task, 'create', revision='', request_id=request_id)
    again = change(task, 'create', revision='', request_id=request_id)
    assert again == result
    with pytest.raises(OrgError, match='TASK_REQUEST_CONFLICT'):
        change(task, 'start', revision=result['task']['revision'], request_id=request_id)
    with tasks.service.engine.connect() as conn:
        assert len(conn.execute(select(schema.workspace_task_event)).all()) == 1
    assert tasks.read('test-token', linked[5], channel)['task'] == result['task']


def test_concurrent_same_revision_has_one_winner(task):
    revision = change(task, 'create')['task']['revision']
    def start(_):
        try: return change(task, 'start', revision=revision)['task']['status']
        except OrgError as exc: return exc.code
    with ThreadPoolExecutor(max_workers=2) as pool: outcomes = list(pool.map(start, range(2)))
    assert sorted(outcomes) == ['TASK_CONFLICT', 'in_progress']


def test_revocation_during_commit_rolls_back_task_and_history(task, monkeypatch):
    tasks, _, child, _, _, _ = task
    original = tasks._snapshot; count = []
    def snapshot(*args):
        count.append(1)
        if len(count) == 3: child[3]['content']['membership'] = 'leave'
        return original(*args)
    monkeypatch.setattr(tasks, '_snapshot', snapshot)
    with pytest.raises(OrgError): change(task, 'create', revision='')
    with tasks.service.engine.connect() as conn:
        assert not conn.execute(select(schema.workspace_channel_task)).first()
        assert not conn.execute(select(schema.workspace_task_event)).first()


def test_read_rechecks_membership(task, monkeypatch):
    tasks, channel, child, linked, _, _ = task
    change(task, 'create')
    original = tasks._snapshot; count = []
    def snapshot(*args):
        count.append(1)
        if len(count) == 2: child[3]['content']['membership'] = 'leave'
        return original(*args)
    monkeypatch.setattr(tasks, '_snapshot', snapshot)
    with pytest.raises(OrgError): tasks.read('test-token', linked[5], channel)


@pytest.mark.parametrize('note', ['', ' ', 'x' * 4001, '\ud800', 'bad\x00text', '😀' * 2001], ids=['empty', 'space', 'long', 'surrogate', 'control', 'utf16'])
def test_delivery_validation_does_not_advance(task, note):
    change(task, 'create'); change(task, 'start')
    with pytest.raises(OrgError, match='INVALID_REQUEST'): change(task, 'submit', note)


def test_database_failure_rolls_back_history_and_task(task, monkeypatch):
    from sqlalchemy import event
    from sqlalchemy.exc import OperationalError
    tasks = task[0]
    def fail(conn, cursor, statement, parameters, context, executemany):
        if statement.startswith('INSERT INTO org_workspace_task_event'):
            raise OperationalError('redacted', {}, RuntimeError())
    event.listen(tasks.service.engine, 'before_cursor_execute', fail)
    try:
        with pytest.raises(OrgError, match='TASK_UNAVAILABLE'): change(task, 'create')
    finally: event.remove(tasks.service.engine, 'before_cursor_execute', fail)
    with tasks.service.engine.connect() as conn:
        assert not conn.execute(select(schema.workspace_channel_task)).first()


def test_archive_blocks_advancement(task, archive):
    tasks, channel, _, linked, _, _ = task
    change(task, 'create')
    archiver = archive[0]
    fingerprint = archiver.preview('test-token', linked[5], channel)['fingerprint']
    archiver.archive('test-token', linked[5], channel, fingerprint)
    result = tasks.read('test-token', linked[5], channel)
    assert not result['allowed_actions'] and result['blocked_reason'] == 'TASK_CHANNEL_ARCHIVED'
    with pytest.raises(OrgError, match='TASK_CHANNEL_ARCHIVED'): change(task, 'start')




def prepare_clarification(task):
    import json
    from sqlalchemy import insert
    tasks, channel, _, linked, _, _ = task
    current = change(task, 'create')['task']
    with tasks.service.engine.begin() as conn:
        conn.execute(insert(schema.workspace_task_plan).values(namespace=tasks.service.namespace,
            server_name=tasks.verifier.server_name,room_id=linked[5],channel=channel,
            revision=current['revision'],ai_revision='a'*32,actor=current['owner'],status='succeeded',
            plan=json.dumps({'summary':'Need the audience','steps':[{'title':'Draft','output':'Document'}],
                'questions':['Who is the audience?']}),created_at=1,updated_at=1))
        conn.execute(insert(schema.workspace_task_ai_choice).values(namespace=tasks.service.namespace,
            server_name=tasks.verifier.server_name,room_id=linked[5],channel=channel,
            revision=current['revision'],choice_revision='b'*32,mode='manual',model='chosen-model'))
    return current


def test_clarification_persists_context_and_preserves_manual_model(task):
    tasks, channel, _, linked, _, _ = task
    old = prepare_clarification(task)
    request_id = str(uuid.uuid4())
    result = change(task,'clarify','Three product designers',revision=old['revision'],request_id=request_id)
    assert result['task']['revision'] != old['revision']
    assert result['task']['status']=='draft'
    with pytest.raises(OrgError, match='TASK_PLAN_CONFIRMATION_REQUIRED'):
        change(task, 'start')
    assert result['task']['owner']==old['owner'] and result['task']['reviewer']==old['reviewer']
    assert result['task']['conversation'][0]['questions']==['Who is the audience?']
    assert 'Three product designers' in result['task']['goal']
    assert tasks.read('test-token',linked[5],channel)['task']==result['task']
    again=change(task,'clarify','Three product designers',revision=old['revision'],request_id=request_id)
    assert again['task']==result['task']
    with tasks.service.engine.connect() as conn:
        row=conn.execute(select(schema.workspace_task_ai_choice).where(schema.workspace_task_ai_choice.c.revision==result['task']['revision'])).mappings().one()
        assert row['mode']=='manual' and row['model']=='chosen-model'
    with pytest.raises(OrgError,match='TASK_CONFLICT'):
        change(task,'clarify','Late answer',revision=old['revision'])


@pytest.mark.parametrize('case',['no_plan','reviewer','lost_reviewer','running','oversize'])
def test_clarification_rejects_unsafe_or_unbounded_updates(task,case):
    tasks, channel, child, linked, _, definition=task
    old=prepare_clarification(task)
    if case=='reviewer': linked[2][0]=linked[4](definition['reviewer'])
    if case=='lost_reviewer': child[4]['event_id']='$rejoined'
    if case in {'no_plan','running'}:
        from sqlalchemy import update
        with tasks.service.engine.begin() as conn:
            conn.execute(update(schema.workspace_task_plan).values(status='running' if case=='running' else 'uncertain'))
    with pytest.raises(OrgError):
        change(task,'clarify','x'*2000 if case=='oversize' else 'Answer')
    assert tasks.read('test-token',linked[5],channel)['task']['revision']==old['revision']


def save_plan(task, plan, revision=None, request_id=None):
    tasks, channel, _, linked, _, _ = task
    revision = revision or tasks.read('test-token', linked[5], channel)['task']['revision']
    return tasks.change('test-token', linked[5], channel, 'edit_plan', revision,
                        request_id or str(uuid.uuid4()), {'plan': plan})


def confirm_plan(task, row, request_id=None):
    tasks, channel, _, linked, _, _ = task
    return tasks.change('test-token', linked[5], channel, 'confirm_plan', row['revision'],
        request_id or str(uuid.uuid4()), {'plan_version': row['work_plan']['version']})


def test_plan_edit_confirm_stale_requests_and_start_gate(task):
    tasks, channel, _, linked, _, _ = task
    original = prepare_clarification(task)
    with pytest.raises(OrgError, match='TASK_PLAN_CONFIRMATION_REQUIRED'):
        change(task, 'start')
    plan = {'summary': 'Updated plan', 'steps': [{'title': 'Inspect', 'output': 'Signed report'}], 'questions': []}
    request_id = str(uuid.uuid4())
    edited = save_plan(task, plan, request_id=request_id)['task']
    assert edited['revision'] != original['revision']
    assert edited['work_plan']['number'] == 1 and edited['work_plan']['status'] == 'draft'
    assert save_plan(task, plan, revision=original['revision'], request_id=request_id)['task'] == edited
    with pytest.raises(OrgError, match='TASK_PLAN_CONFIRMATION_REQUIRED'):
        change(task, 'start')
    confirmed = confirm_plan(task, edited)['task']
    assert confirmed['work_plan']['status'] == 'confirmed'
    assert tasks.read('test-token', linked[5], channel)['task'] == confirmed
    with tasks.service.engine.connect() as conn:
        snapshot = tasks._snapshot('test-token', linked[5], channel)
        assert tasks.require_confirmed_plan(conn, snapshot, tasks._row(conn, linked[5], channel),
            confirmed['revision'], confirmed['work_plan']['version'])['steps'] == plan['steps']
    updated = save_plan(task, {**plan, 'steps': [{'title': 'Inspect twice', 'output': 'Two signed reports'}]})['task']
    assert updated['work_plan']['number'] == 2 and updated['work_plan']['status'] == 'draft'
    assert updated['plan_history'][0] == confirmed['work_plan']
    with pytest.raises(OrgError, match='TASK_CONFLICT'):
        confirm_plan(task, edited)
    with tasks.service.engine.connect() as conn:
        with pytest.raises(OrgError):
            tasks.require_confirmed_plan(conn, snapshot, tasks._row(conn, linked[5], channel),
                updated['revision'], confirmed['work_plan']['version'])
    with pytest.raises(OrgError):
        change(task, 'start', revision=confirmed['revision'])
    confirm_plan(task, updated)
    assert change(task, 'start')['task']['status'] == 'in_progress'
    with pytest.raises(OrgError, match='FORBIDDEN'):
        save_plan(task, plan)
    change(task, 'cancel', 'Test cancellation'); reopened = change(task, 'reopen', 'Revise requirements')['task']
    assert reopened['work_plan']['status'] == 'draft'
    with pytest.raises(OrgError, match='TASK_PLAN_CONFIRMATION_REQUIRED'):
        change(task, 'start')


@pytest.mark.parametrize('case', ['reviewer', 'lost_reviewer', 'questions', 'invalid_steps', 'invalid_field'])
def test_plan_rejects_untrusted_or_unresolved_confirmation(task, case):
    _, _, child, linked, _, definition = task
    prepare_clarification(task)
    plan = {'summary': 'Plan', 'steps': [{'title': 'Inspect', 'output': 'Report'}], 'questions': []}
    if case == 'questions': plan['questions'] = ['When?']
    if case == 'invalid_steps': plan['steps'] = []
    if case == 'invalid_field': plan['execute'] = True
    if case in {'invalid_steps', 'invalid_field'}:
        with pytest.raises(OrgError): save_plan(task, plan)
        return
    edited = save_plan(task, plan)['task']
    if case == 'reviewer': linked[2][0] = linked[4](definition['reviewer'])
    if case == 'lost_reviewer': child[4]['event_id'] = '$rejoined'
    with pytest.raises(OrgError): confirm_plan(task, edited)




@pytest.mark.parametrize('case', ['goal', 'steps', 'actor'])
def test_confirmed_plan_binding_cannot_authorize_changed_content(task,case):
    import json
    from sqlalchemy import update
    tasks, channel, _, linked, _, definition=task
    prepare_clarification(task)
    edited=save_plan(task,{'summary':'Plan','steps':[{'title':'Inspect','output':'Report'}],'questions':[]})['task']
    confirmed=confirm_plan(task,edited)['task']
    with tasks.service.engine.begin() as conn:
        row=tasks._row(conn,linked[5],channel)
        data=json.loads(row['definition'])
        if case=='goal': data['goal']='Another task'
        if case=='steps': data['work_plan']['steps'][0]['output']='Different output'
        conn.execute(update(schema.workspace_channel_task).values(definition=json.dumps(data)))
    if case=='actor':linked[2][0]=linked[4](definition['reviewer'])
    with tasks.service.engine.connect() as conn:
        with pytest.raises(OrgError):
            tasks.require_confirmed_plan(conn,tasks._snapshot('test-token',linked[5],channel),
                tasks._row(conn,linked[5],channel),confirmed['revision'],confirmed['work_plan']['version'])






def test_manual_plan_needs_no_model_but_keeps_confirmation_and_member_gates(task):
    tasks, channel, child, linked, _, definition = task
    change(task, 'create')
    plan = {'summary': 'Human authored', 'steps': [{'title': 'Write', 'output': 'Synthetic report'}], 'questions': []}
    edited = save_plan(task, plan)['task']
    with tasks.service.engine.connect() as conn:
        assert not conn.execute(select(schema.workspace_task_plan)).first()
    with pytest.raises(OrgError, match='TASK_PLAN_CONFIRMATION_REQUIRED'):
        change(task, 'start')
    confirm_plan(task, edited)
    child[4]['event_id'] = '$changed-reviewer-membership'
    with pytest.raises(OrgError):
        change(task, 'start')


def test_singleton_organization_can_confirm_execute_and_review(task):
    tasks, channel, _, linked, _, definition = task
    linked[1][4]['content']['membership'] = 'leave'
    definition['reviewer'] = definition['owner']
    assert tasks._snapshot('test-token', linked[5], channel)['self_review_allowed']
    change(task, 'create')
    change(task, 'start')
    change(task, 'submit', 'Completed document')
    assert change(task, 'approve')['task']['status'] == 'completed'


def test_single_channel_member_does_not_mean_singleton_organization(task):
    tasks, channel, child, linked, _, definition = task
    child[4]['content']['membership'] = 'leave'
    definition['reviewer'] = definition['owner']
    assert not tasks._snapshot('test-token', linked[5], channel)['self_review_allowed']
    with pytest.raises(OrgError, match='TASK_INDEPENDENT_REVIEWER'):
        change(task, 'create')


def test_new_organization_member_blocks_existing_self_review_task(task):
    tasks, channel, _, linked, _, definition = task
    linked[1][4]['content']['membership'] = 'leave'
    definition['reviewer'] = definition['owner']
    change(task, 'create')
    linked[1][4]['content']['membership'] = 'join'
    with pytest.raises(OrgError, match='FORBIDDEN'):
        change(task, 'start')
    assert 'cancel' in tasks.read('test-token', linked[5], channel)['allowed_actions']


def test_unmapped_joined_member_prevents_singleton_exception(task):
    tasks, channel, _, linked, _, definition = task
    linked[1][4]['state_key'] = '@external:elsewhere.test'
    definition['reviewer'] = definition['owner']
    with pytest.raises(OrgError, match='TASK_INDEPENDENT_REVIEWER'):
        change(task, 'create')


def test_revision_plan_updates_criteria_only_for_owner_and_preserves_previous(task):
    tasks, channel, _, linked, _, definition = task
    current = change(task, 'create')['task']
    plan = dict(summary='Draft', steps=[dict(title='Write', output='Paragraph')], questions=[])
    first = tasks.change('test-token', linked[5], channel, 'edit_plan', current['revision'],
        str(uuid.uuid4()), dict(plan=plan))['task']
    linked[2][0] = linked[4](definition['reviewer'])
    with pytest.raises(OrgError, match='FORBIDDEN'):
        tasks.change('test-token', linked[5], channel, 'edit_plan', first['revision'],
            str(uuid.uuid4()), dict(plan=plan, goal='Shorter draft', acceptance='40 characters'))
    linked[2][0] = linked[4](definition['owner'])
    revised = tasks.change('test-token', linked[5], channel, 'edit_plan', first['revision'],
        str(uuid.uuid4()), dict(plan=plan, goal='Shorter draft', acceptance='40 characters'))['task']
    assert revised['goal'] == 'Shorter draft' and revised['acceptance'] == '40 characters'
    assert revised['work_plan']['status'] == 'draft'
    assert revised['plan_history'][-1]['acceptance'] == definition['acceptance']
