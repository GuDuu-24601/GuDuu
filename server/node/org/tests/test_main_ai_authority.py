# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Main AI privilege rings, durable escalations, grants, broker and HTTP contract."""
import json
import pytest
from sqlalchemy import insert

from guduu_node_org import main_ai_authority as policy
from guduu_node_org.channel_ai_schema import turns
from guduu_node_org.main_ai_broker import MainAIBroker
from guduu_node_org.main_ai_escalations import MainAIEscalations
from guduu_node_org.service import OrgError
from main_ai_control_support import client, environment, headers, snapshot

PATH = '/organizations/api/v1/workspace/main-ai-authority'


@pytest.fixture
def env():
    env = environment()
    env.membership.set('owner-token', '!bug:test', snapshot('guduu1owner', 'fp-bug'))
    env.membership.set('owner-token', '!ops:test', snapshot('guduu1owner', 'fp-ops'))
    env.membership.set('other-token', '!bug:test', snapshot('guduu1other', 'fp-other', manager=False))
    env.service.escalations = MainAIEscalations(env.service)
    env.service.broker = MainAIBroker(env.service)
    return env


def github(esc, room='!bug:test', **kw):
    args = dict(capability='connector.github', request_kind='permission', scope='channel', reason='Inspect PR checks.')
    return esc.create('owner-token', room, **{**args, **kw})


def state(esc, room, escalation_id):
    return next(e['state'] for e in esc.read_channel('owner-token', room)['escalations'] if e['id'] == escalation_id)


def test_ring_policy_distinguishes_system_channel_grants_and_l3_isolation():
    res = policy.evaluate('channel', 'connector.github', request_kind='permission')
    assert (res['allowed'], res['requires'], res['initial_state']) == (False, 'human', 'pending_human')
    res = policy.evaluate('channel', 'channel.cross_read', request_kind='broker', personal=True)
    assert (res['requires'], res['initial_state']) == ('main_ai', 'pending_main_ai')
    assert policy.evaluate('channel', 'connector.github', granted=('connector.github',))['allowed'] is True
    for ring in policy.RINGS:
        ev = policy.evaluate(ring, 'terminal.self_evolve', granted=('terminal.self_evolve',), request_kind='develop')
        assert (ev['allowed'], ev['requires'], ev['recommended_path'], ev['isolated_worktree']) == (
            False, 'human', 'terminal_dev', True)
    with pytest.raises(ValueError):
        policy.validate_escalation_input(capability='connector.github', request_kind='permission',
                                         scope='system', reason='x')
    with pytest.raises(ValueError):
        policy.normalize_policy({'auto_broker_l1': 'yes'})
    assert policy.normalize_policy({'l3_human_approval_required': False})['l3_human_approval_required'] is True


def test_escalation_lifecycle_across_channels_and_system_control_plane(env):
    esc = env.service.escalations
    bug = github(esc)
    assert (bug['state'], bug['tier'], bug['task_id']) == ('pending_human', 'L2', None)
    ops = esc.create('owner-token', '!ops:test', capability='channel.cross_read', request_kind='broker',
                     scope='once', reason='Read the release summary.')
    assert ops['state'] == 'pending_main_ai'

    system = esc.read_system('owner-token')
    assert system['ring'] == 'system' and system['pending_count'] == 2
    assert {item['room_id'] for item in system['escalations']} == {'!bug:test', '!ops:test'}

    assert esc.resolve('owner-token', '!bug:test', bug['id'], 'approve_channel')['state'] == 'approved_channel'
    assert [g['capability'] for g in esc.read_channel('owner-token', '!bug:test')['granted']] == ['connector.github']
    assert esc.revoke_grant('owner-token', '!bug:test', 'connector.github')['state'] == 'revoked'
    assert esc.read_channel('owner-token', '!bug:test')['granted'] == []

    assert esc.resolve('owner-token', '!ops:test', ops['id'], 'escalate_human')['state'] == 'pending_human'
    assert esc.resolve('owner-token', '!ops:test', ops['id'], 'approve_once')['state'] == 'approved_once'
    with pytest.raises(OrgError) as exc:
        esc.resolve('owner-token', '!ops:test', ops['id'], 'complete')
    assert exc.value.status == 400
    done = esc.resolve('owner-token', '!ops:test', ops['id'], 'complete', result_summary='Release verified.')
    assert (done['state'], done['result_summary']) == ('completed', 'Release verified.')
    with pytest.raises(OrgError) as exc:
        esc.resolve('owner-token', '!ops:test', ops['id'], 'approve_once')
    assert exc.value.status == 409


def test_l3_gap_dispatches_isolated_terminal_brief_and_never_becomes_a_channel_grant(env):
    esc = env.service.escalations
    gap = esc.create('owner-token', '!bug:test', capability='system.capability_gap', request_kind='develop',
                     scope='system', reason='Needs native issue sync.', proposed_action='Add an adapter.')
    assert gap['state'] == 'pending_human' and gap['isolated_worktree'] is True
    with pytest.raises(OrgError):
        esc.resolve('owner-token', '!bug:test', gap['id'], 'approve_channel')
    dispatched = esc.resolve('owner-token', '!bug:test', gap['id'], 'dispatch_terminal', terminal_slot='main-ai',
                             note='Target branch dev/issue-sync')
    assert dispatched['state'] == 'dispatched_terminal' and dispatched['terminal_slot'] == 'main-ai'
    assert 'isolated git worktree' in dispatched['terminal_brief'] and 'dev/issue-sync' in dispatched['terminal_brief']
    with pytest.raises(OrgError):
        env.service.broker.execute('owner-token', '!bug:test', gap['id'])


def test_other_accounts_and_changed_membership_never_see_or_resolve_escalations(env):
    esc = env.service.escalations
    req = github(esc, scope='once')
    with pytest.raises(OrgError) as exc:
        esc.resolve('other-token', '!bug:test', req['id'], 'approve_once')
    assert exc.value.status == 403
    assert esc.read_system('other-token')['escalations'] == []

    # A rejoin or power change produces a new fingerprint: old rows are hidden and inert.
    env.membership.set('owner-token', '!bug:test', snapshot('guduu1owner', 'fp-bug-rejoined'))
    assert esc.read_system('owner-token')['escalations'] == []
    with pytest.raises(OrgError) as exc:
        esc.resolve('owner-token', '!bug:test', req['id'], 'approve_once')
    assert exc.value.status == 404
    # Leaving the channel hides it from the system view as well.
    env.membership.drop('owner-token', '!ops:test')
    assert esc.read_system('owner-token')['pending_count'] == 0


def test_shared_channels_always_need_human_approval_and_policy_can_disable_l2_grants(env):
    esc = env.service.escalations
    members = {'guduu1owner': dict(bindings=['$a'], name='o'), 'guduu1peer': dict(bindings=['$b'], name='p')}
    env.membership.set('owner-token', '!team:test', snapshot('guduu1owner', 'fp-team', members=members))
    shared = esc.create('owner-token', '!team:test', capability='channel.cross_read', request_kind='broker',
                        scope='once', reason='Read release notes.')
    assert shared['state'] == 'pending_human' and shared['multi_member'] is True

    esc.update_policy('owner-token', {'allow_channel_grants_l2': False})
    req = github(esc)
    with pytest.raises(OrgError) as exc:
        esc.resolve('owner-token', '!bug:test', req['id'], 'approve_channel')
    assert exc.value.code == 'POLICY_DISABLED'
    assert esc.resolve('owner-token', '!bug:test', req['id'], 'approve_once')['state'] == 'approved_once'
    with pytest.raises(OrgError):
        esc.update_policy('owner-token', {'l3_human_approval_required': False})


def test_broker_runs_only_verified_reads_and_never_fakes_unbound_writes(env):
    esc, broker = env.service.escalations, env.service.broker
    env.membership.set('owner-token', '!rel:test', snapshot('guduu1owner', 'fp-rel'))
    owner = {'guduu1owner': ['$join-guduu1owner']}
    with env.engine.begin() as conn:
        for seq, audience, text in ((1, owner, 'Release 1.2 shipped'), (2, {'guduu1x': ['$x']}, 'hidden draft')):
            row = dict(**env.c.values('!rel:test', '!rel:test'), id=f'{seq:032x}', sequence=seq, actor='guduu1owner',
                       binding='fp-rel', audience=json.dumps(audience), status='succeeded', model='m',
                       model_revision='r', created_at=1000)
            conn.execute(insert(turns).values(**row, document=env.c.seal(row, {'text': text, 'result': {'reply': 'ok'}})))
    read = esc.create('owner-token', '!ops:test', capability='channel.cross_read', request_kind='broker',
                      scope='once', reason='Read release channel.')
    outcome = broker.execute('owner-token', '!ops:test', read['id'], params={'target_room': '!rel:test'})
    assert outcome['status'] == 'executed' and outcome['escalation']['state'] == 'completed'
    assert 'Release 1.2 shipped' in outcome['summary'] and 'hidden draft' not in outcome['summary']

    # L1 auto-brokering respects the account policy.
    esc.update_policy('owner-token', {'auto_broker_l1': False})
    again = esc.create('owner-token', '!ops:test', capability='channel.cross_read', request_kind='broker',
                       scope='once', reason='Read again.')
    with pytest.raises(OrgError) as exc:
        broker.execute('owner-token', '!ops:test', again['id'], params={'target_room': '!rel:test'})
    assert exc.value.code == 'HUMAN_APPROVAL_REQUIRED'
    # No access to the target: nothing is read and the escalation is not completed.
    esc.resolve('owner-token', '!ops:test', again['id'], 'approve_once')
    with pytest.raises(OrgError):
        broker.execute('owner-token', '!ops:test', again['id'], params={'target_room': '!secret:test'})
    assert state(esc, '!ops:test', again['id']) == 'approved_once'

    manage = esc.create('owner-token', '!bug:test', capability='channel.manage', request_kind='permission',
                        scope='once', reason='Rename channel.')
    esc.resolve('owner-token', '!bug:test', manage['id'], 'approve_once')
    result = broker.execute('owner-token', '!bug:test', manage['id'],
                            params={'operation': 'set_name', 'value': 'x'})
    assert result['status'] == 'awaiting_confirmation'
    assert state(esc, '!bug:test', manage['id']) == 'approved_once'


def test_http_contract_matches_native_client_calls(env):
    http = client(env.service)
    h = headers()
    assert http.get(PATH, query_string={'scope': 'system'}).status_code == 401
    assert http.get(PATH, query_string={'scope': 'system'}, headers={**h, 'Origin': 'https://evil.test'}).status_code == 403
    assert http.get(PATH, query_string={'bad': '1'}, headers=h).status_code == 400

    # HomeModel.requestChannelEscalation: no channel when it equals the room, no task_id.
    body = dict(action='request', consent=True, room_id='!bug:test', capability='connector.github',
                request_kind='permission', scope='channel', reason='Connect repository.')
    assert http.post(PATH, json={**body, 'consent': False}, headers=h).status_code == 400
    assert http.post(PATH, json={**body, 'task_id': 'a' * 32}, headers=h).status_code == 400
    assert http.post(PATH, json=body, headers={'Authorization': 'Bearer owner-token'}).status_code == 403
    created = http.post(PATH, json=body, headers=h)
    assert created.status_code == 200 and created.get_json()['channel']['ring'] == 'channel'
    esc_id = created.get_json()['escalation']['id']

    system = http.get(PATH, query_string={'scope': 'system'}, headers=h).get_json()
    assert system['pending_count'] == 1
    assert {'escalations', 'granted', 'capabilities', 'pending_count'} <= set(system)
    item = system['escalations'][0]
    assert {'id', 'room_id', 'channel', 'state', 'tier', 'capability', 'reason', 'result_summary',
            'isolated_worktree', 'multi_member'} <= set(item)

    resolved = http.post(PATH, json=dict(action='resolve', consent=True, room_id='!bug:test', escalation_id=esc_id,
                                         decision='approve_channel', view='system'), headers=h).get_json()
    assert resolved['escalation']['state'] == 'approved_channel' and resolved['system']['pending_count'] == 0
    grant = resolved['system']['granted'][0]
    assert (grant['capability'], grant['room_id']) == ('connector.github', '!bug:test')

    broker = http.post(PATH, json=dict(action='broker_execute', consent=True, room_id='!bug:test',
                                       escalation_id=esc_id, view='system'), headers=h)
    assert broker.status_code == 200 and broker.get_json()['status'] == 'unavailable'
    assert broker.get_json()['message'] and 'system' in broker.get_json()

    revoked = http.post(PATH, json=dict(action='revoke', consent=True, room_id='!bug:test',
                                        capability='connector.github', view='system'), headers=h).get_json()
    assert revoked['grant']['state'] == 'revoked' and revoked['system']['granted'] == []
    other = http.post(PATH, json=dict(action='revoke', consent=True, room_id='!bug:test',
                                      capability='connector.github'), headers=headers('other-token'))
    assert other.status_code == 403


def test_http_reports_unavailable_without_tables_or_service():
    bare = environment(install=())
    bare.service.escalations = MainAIEscalations(bare.service)
    bare.membership.set('owner-token', '!bug:test', snapshot('guduu1owner', 'fp'))
    response = client(bare.service).get(PATH, query_string={'scope': 'system'}, headers=headers())
    assert (response.status_code, response.get_json()['error']) == (503, 'AUTHORITY_UNAVAILABLE')
    response = client(None).get(PATH, query_string={'scope': 'system'}, headers=headers())
    assert response.status_code == 503
