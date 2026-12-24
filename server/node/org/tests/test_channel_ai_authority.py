# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
import copy
import pytest
from guduu_node_org.channel_ai_authority import ChannelAIAuthority
from guduu_node_org.channel_ai_contract import result, digest
from guduu_node_org.workspace_channel_task import WorkspaceChannelTasks
from guduu_node_org.service import OrgError
from workspace_fixtures import personal
from workspace_fixtures import direct
from test_workspace import linked


def authority(fixture):
    return ChannelAIAuthority(WorkspaceChannelTasks(fixture[-1]))


def test_personal_owner_and_invited_member_have_real_channel_access(personal):
    auth = authority(personal)
    _, room, _, identity, _, pair, *_ = personal
    owner = auth.snapshot('test-token', room, room, write=True)
    assert owner['personal'] and owner['manager']
    audience = auth.audience(owner)
    identity[0] = pair[1]
    invited = auth.snapshot('test-token', room, room, write=True)
    assert invited['personal'] and not invited['manager']
    assert auth.visible(invited, audience)


def test_personal_rejoin_does_not_inherit_shared_ai_history(personal):
    auth = authority(personal)
    _, room, events, *_ = personal
    original = auth.snapshot('test-token', room, room)
    events[3]['event_id'] = '$rejoined'
    assert not auth.visible(auth.snapshot('test-token', room, room), auth.audience(original))


@pytest.mark.parametrize('change', ['encrypted', 'organization', 'parent', 'federated', 'public', 'leave', 'not_joined', 'write_denied'])
def test_personal_invalid_scope_or_permission_fails_closed(personal, change):
    auth = authority(personal)
    _, room, events, _, joined, pair, *_ = personal
    if change == 'encrypted': events.append(dict(type='m.room.encryption', state_key='', content={}))
    elif change == 'organization': events[0]['content']['co.guduu.organization'] = '!organization:node.test'
    elif change == 'parent': events.append(dict(type='m.space.parent', state_key='!other:node.test', content={'via':['node.test']}))
    elif change == 'federated': events[0]['content']['m.federate'] = True
    elif change == 'public': next(e for e in events if e['type'] == 'm.room.join_rules')['content']['join_rule'] = 'public'
    elif change == 'leave': events[3]['content']['membership'] = 'leave'
    elif change == 'not_joined': joined[0] = []
    else: events[2]['content']['users'][pair[0]] = -1
    with pytest.raises(OrgError): auth.snapshot('test-token', room, room, write=True)


def test_contract_bounds_plan_and_never_accepts_tool_authority():
    draft = dict(reply='Here is a draft.', plan=dict(goal='A proposal', acceptance='One document',
        summary='Draft proposal', steps=[dict(title='Draft', output='A document')], questions=[]))
    clean = result(draft)
    assert digest(clean['plan']) == digest(copy.deepcopy(clean['plan']))
    changed = copy.deepcopy(draft); changed['plan']['goal'] = 'Changed goal'
    assert digest(result(changed)['plan']) != digest(clean['plan'])
    for field in ('tools', 'execute', 'owner', 'authorization'):
        bad = copy.deepcopy(draft); bad['plan'][field] = True
        with pytest.raises(OrgError): result(bad)
    draft['plan']['steps'] *= 4
    with pytest.raises(OrgError): result(draft)
    assert result(dict(reply='An ordinary answer', plan=None))['plan'] is None
