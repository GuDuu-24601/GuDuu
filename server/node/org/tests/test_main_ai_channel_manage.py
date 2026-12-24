# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Brokered channel.manage: content-bound confirmation, single use, uncertainty and reconciliation."""
import pytest

from guduu_node_org.main_ai_broker import MainAIBroker, StateWriteUncertain
from guduu_node_org.main_ai_escalations import MainAIEscalations
from guduu_node_org.service import OrgError
from main_ai_control_support import client, environment, headers, snapshot

PATH = '/organizations/api/v1/workspace/main-ai-authority'
RENAME = {'operation': 'set_name', 'value': 'Release room'}


@pytest.fixture
def env():
    env = environment()
    env.membership.set('owner-token', '!bug:test', snapshot('guduu1owner', 'fp-bug'))
    s = env.service
    s.escalations, s.broker = MainAIEscalations(s), MainAIBroker(s)
    env.room_state['!bug:test'] = {('m.room.name', ''): dict(event_id='$name1', content={'name': 'Bug room'})}
    env.writes = []
    env.outcome = ['ok']

    def writer(token, room, kind, content):
        env.writes.append((room, kind, content))
        if env.outcome[0] == 'uncertain':
            raise StateWriteUncertain()
        if env.outcome[0] == 'rejected':
            raise OrgError('CHANNEL_MANAGE_REJECTED', 409)
        env.room_state[room] = {(kind, ''): dict(event_id='$name2', content=content)}
        return '$name2'
    s.broker.state_writer = writer
    req = s.escalations.create('owner-token', '!bug:test', capability='channel.manage', request_kind='permission',
                               scope='once', reason='Rename for the release.')
    s.escalations.resolve('owner-token', '!bug:test', req['id'], 'approve_once')
    env.esc_id = req['id']
    return env


def execute(env, params=RENAME, confirmation=None, token='owner-token'):
    return env.service.broker.execute(token, '!bug:test', env.esc_id, params=params, confirmation=confirmation)


def test_first_call_shows_exact_change_and_writes_only_with_matching_confirmation(env):
    card = execute(env)
    assert card['status'] == 'awaiting_confirmation' and env.writes == []
    assert card['change'] == dict(room_id='!bug:test', channel='!bug:test', operation='set_name', field='name',
                                  current='Bug room', proposed='Release room')
    assert card['confirmation'] and card['expires_at'] == 1600 and len(card['state_revision']) == 64
    for params in ({'operation': 'set_name', 'value': 'Other'}, {'operation': 'set_topic', 'value': 'Release room'}):
        with pytest.raises(OrgError) as exc:
            execute(env, params, card['confirmation'])
        assert exc.value.code == 'CONFIRMATION_REQUIRED'
    with pytest.raises(OrgError):
        execute(env, RENAME, 'forged')
    done = execute(env, RENAME, card['confirmation'])
    assert done['status'] == 'executed' and done['escalation']['state'] == 'completed'
    assert env.writes == [('!bug:test', 'm.room.name', {'name': 'Release room'})]
    with pytest.raises(OrgError):
        execute(env, RENAME, card['confirmation'])
    assert len(env.writes) == 1


def test_confirmation_is_refused_after_state_change_expiry_or_lost_manager_rights(env):
    card = execute(env)
    env.room_state['!bug:test'] = {('m.room.name', ''): dict(event_id='$other', content={'name': 'Renamed elsewhere'})}
    with pytest.raises(OrgError) as exc:
        execute(env, RENAME, card['confirmation'])
    assert exc.value.code == 'CONFIRMATION_REQUIRED'

    card = execute(env)
    env.now[0] += 601
    with pytest.raises(OrgError):
        execute(env, RENAME, card['confirmation'])

    card = execute(env)
    env.membership.set('owner-token', '!bug:test', snapshot('guduu1owner', 'fp-bug', manager=False))
    with pytest.raises(OrgError) as exc:
        execute(env, RENAME, card['confirmation'])
    assert exc.value.status == 403
    # A power-level change alters the fingerprint, which is part of the revision.
    env.membership.set('owner-token', '!bug:test', snapshot('guduu1owner', 'fp-bug'))
    assert env.writes == []


def test_uncertain_result_is_recorded_never_replayed_and_reconciled_from_room_state(env):
    env.outcome[0] = 'uncertain'
    card = execute(env)
    result = execute(env, RENAME, card['confirmation'])
    assert result['status'] == 'uncertain' and result['escalation']['state'] == 'uncertain'
    assert len(env.writes) == 1
    # Neither a new confirmation request nor deny can hide the uncertain write.
    with pytest.raises(OrgError):
        env.service.escalations.resolve('owner-token', '!bug:test', env.esc_id, 'deny')
    # The homeserver had in fact applied it: reconcile reads state and completes, no second write.
    env.room_state['!bug:test'] = {('m.room.name', ''): dict(event_id='$name2', content={'name': 'Release room'})}
    settled = execute(env, {})
    assert settled['status'] == 'executed' and settled['escalation']['state'] == 'completed'
    assert len(env.writes) == 1


def test_unapplied_uncertain_write_returns_to_approved_and_needs_a_new_confirmation(env):
    env.outcome[0] = 'uncertain'
    card = execute(env)
    execute(env, RENAME, card['confirmation'])
    settled = execute(env, {})
    assert settled['status'] == 'not_applied' and settled['escalation']['state'] == 'approved_once'
    with pytest.raises(OrgError) as exc:
        execute(env, RENAME, card['confirmation'])
    assert exc.value.code == 'ALREADY_SUBMITTED'
    env.outcome[0] = 'ok'
    fresh = execute(env)
    assert execute(env, RENAME, fresh['confirmation'])['status'] == 'executed'
    assert len(env.writes) == 2


def test_definitive_rejection_keeps_the_approval_and_consumes_the_confirmation(env):
    env.outcome[0] = 'rejected'
    card = execute(env)
    with pytest.raises(OrgError) as exc:
        execute(env, RENAME, card['confirmation'])
    assert exc.value.code == 'CHANNEL_MANAGE_REJECTED'
    state = env.service.escalations.read_channel('owner-token', '!bug:test')['escalations'][0]['state']
    assert state == 'approved_once'
    with pytest.raises(OrgError) as exc:
        execute(env, RENAME, card['confirmation'])
    assert exc.value.code == 'ALREADY_SUBMITTED'


def test_http_confirmation_round_trip(env):
    http = client(env.service)
    body = dict(action='broker_execute', consent=True, room_id='!bug:test', escalation_id=env.esc_id, view='system')
    # The current native button sends no params: refused, nothing written.
    assert http.post(PATH, json=body, headers=headers()).status_code == 400
    card = http.post(PATH, json={**body, 'params': RENAME}, headers=headers()).get_json()
    assert card['status'] == 'awaiting_confirmation' and 'system' in card
    assert set(card) >= {'change', 'confirmation', 'expires_at', 'state_revision', 'escalation_id', 'capability'}
    done = http.post(PATH, json={**body, 'params': RENAME, 'confirmation': card['confirmation']}, headers=headers())
    assert done.status_code == 200 and done.get_json()['status'] == 'executed'
    replay = http.post(PATH, json={**body, 'params': RENAME, 'confirmation': card['confirmation']}, headers=headers())
    assert replay.status_code == 409
