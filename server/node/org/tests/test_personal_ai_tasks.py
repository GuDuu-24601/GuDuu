# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
import uuid
import pytest
from guduu_node_org.personal_ai_tasks import PersonalAITasks
from guduu_node_org.personal_ai_schema import install_schema
from guduu_node_org.service import OrgError
from test_channel_ai_authority import authority
from workspace_fixtures import personal
from workspace_fixtures import direct
from test_workspace import linked


def test_personal_self_confirmation_uses_existing_versioned_lifecycle(personal):
    auth = authority(personal)
    tasks = PersonalAITasks(auth)
    install_schema(tasks.service.engine)
    room = personal[1]
    owner = auth.snapshot('test-token', room, room)['actor']
    def change(action, payload):
        current = tasks.read('test-token', room, room)['task']
        return tasks.change('test-token', room, room, action,
            current['revision'] if current else '', str(uuid.uuid4()), payload)['task']
    change('create', dict(goal='Synthetic draft', acceptance='One paragraph', owner=owner, reviewer=owner))
    plan = change('edit_plan', dict(plan=dict(summary='Write a draft',
        steps=[dict(title='Draft', output='One paragraph')], questions=[])))['work_plan']
    with pytest.raises(OrgError, match='TASK_PLAN_CONFIRMATION_REQUIRED'):
        change('start', dict(note=''))
    change('confirm_plan', dict(plan_version=plan['version']))
    assert change('start', dict(note=''))['status'] == 'in_progress'
    assert change('submit', dict(note='Synthetic deliverable'))['status'] == 'in_review'
    assert change('approve', dict(note=''))['status'] == 'completed'
    # An invited member sees the actual task, but cannot control the owner's task.
    personal[3][0] = personal[5][1]
    assert tasks.read('test-token', room, room)['allowed_actions'] == []
    with pytest.raises(OrgError): change('reopen', dict(note='Change it'))


def test_personal_cannot_assign_task_to_another_member(personal):
    auth = authority(personal); tasks = PersonalAITasks(auth)
    install_schema(tasks.service.engine)
    room = personal[1]
    snapshot = auth.snapshot('test-token', room, room)
    other = next(a for a in snapshot['members'] if a != snapshot['actor'])
    with pytest.raises(OrgError):
        tasks.change('test-token', room, room, 'create', '', str(uuid.uuid4()),
                     dict(goal='Draft', acceptance='Done', owner=other, reviewer=other))
