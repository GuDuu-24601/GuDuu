# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Main AI harness journeys: confirmed reads, content-bound writes and the HTTP contract."""
import pytest

from guduu_node_org.main_ai_broker import MainAIBroker
from guduu_node_org.main_ai_connectors import MainAIConnectors
from guduu_node_org.main_ai_escalations import MainAIEscalations
from guduu_node_org.main_ai_harness import MainAIHarness
from guduu_node_org.main_ai_supervisor import MainAISupervisor
from guduu_node_org.service import OrgError
from main_ai_control_support import client, environment, headers, snapshot

PATH = '/organizations/api/v1/workspace/main-ai-harness'


@pytest.fixture
def env():
    env = environment(install=('supervisor', 'connectors'))
    env.membership.set('owner-token', '!bug:test', snapshot('guduu1owner', 'fp-bug'))
    members = {'guduu1owner': dict(bindings=['$a'], name='o'), 'guduu1peer': dict(bindings=['$b'], name='p')}
    env.membership.set('owner-token', '!team:test', snapshot('guduu1owner', 'fp-team', members=members))
    s = env.service
    s.escalations, s.broker, s.supervisor = MainAIEscalations(s), MainAIBroker(s), MainAISupervisor(s)
    env.imap_calls = []
    s.connectors = MainAIConnectors(
        s, imap_fetcher=lambda cfg, sec, limit=5: env.imap_calls.append(cfg['email']) or [
            dict(title='Invoice overdue', summary='From: billing@example.com')],
        github_fetcher=lambda cfg, sec, repo=None: dict(summary=f"GitHub {repo or cfg['default_repo']}: 0 open."))
    s.harness = MainAIHarness(s)
    s.connectors.connect('owner-token', 'gmail', config={'email': 'owner@gmail.com'}, secret={'password': 'pw-123456'})
    s.connectors.connect('owner-token', 'github', config={'default_repo': 'o/r'}, secret={'token': 'ghp_1234567890'})  # gitleaks:allow
    return env


def test_journey_reads_run_on_confirmation_or_l1_policy_and_mail_cannot_be_sent(env):
    h = env.service.harness
    done = h.run('owner-token', intent='check_email', confirmed=True)
    assert done['status'] == 'executed' and 'Invoice overdue' in done['summary']
    assert h.run('owner-token', intent='check_github', params={'repo': 'GuDuu/x'})['summary'] == 'GitHub GuDuu/x: 0 open.'

    env.service.escalations.update_policy('owner-token', {'auto_broker_l1': False})
    calls = len(env.imap_calls)
    assert h.run('owner-token', intent='check_email')['status'] == 'awaiting_confirmation'
    assert len(env.imap_calls) == calls
    # Shared channels never auto-run, whatever the policy.
    env.service.escalations.update_policy('owner-token', {'auto_broker_l1': True})
    assert h.run('owner-token', intent='check_email', room_id='!team:test')['status'] == 'awaiting_confirmation'

    with pytest.raises(OrgError) as exc:
        h.run('owner-token', intent='send_email_reply', confirmed=True,
              params={'to': 'p@example.com', 'subject': 'Re', 'body': 'ok'})
    assert exc.value.code == 'ACTION_UNAVAILABLE'
    with pytest.raises(OrgError):
        h.run('owner-token', intent='check_email', confirmed=True, params={'operation': 'send_reply'})


def test_journey_writes_need_a_confirmation_bound_to_the_exact_content(env):
    h = env.service.harness
    params = {'source_type': 'channel_state', 'enabled': True, 'interval_seconds': 600, 'label': 'BUG'}
    with pytest.raises(OrgError) as exc:
        h.run('owner-token', intent='watch_channel', confirmed=True, room_id='!bug:test', params=params)
    assert exc.value.code == 'CONFIRMATION_REQUIRED'
    assert env.service.supervisor.read_system('owner-token')['watches'] == []

    card = h.run('owner-token', intent='watch_channel', room_id='!bug:test', params=params)
    assert card['status'] == 'awaiting_confirmation' and card['params'] == params and card['confirmation']
    for changed in ({**params, 'interval_seconds': 60}, {**params, 'label': 'other'}):
        with pytest.raises(OrgError):
            h.run('owner-token', intent='watch_channel', confirmed=True, room_id='!bug:test', params=changed,
                  confirmation=card['confirmation'])
    with pytest.raises(OrgError):
        h.run('other-token', intent='watch_channel', confirmed=True, room_id='!bug:test', params=params,
              confirmation=card['confirmation'])
    env.now[0] += 601
    with pytest.raises(OrgError) as exc:
        h.run('owner-token', intent='watch_channel', confirmed=True, room_id='!bug:test', params=params,
              confirmation=card['confirmation'])
    assert exc.value.code == 'CONFIRMATION_REQUIRED'

    card = h.run('owner-token', intent='watch_channel', room_id='!bug:test', params=params)
    done = h.run('owner-token', intent='watch_channel', confirmed=True, room_id='!bug:test', params=params,
                 confirmation=card['confirmation'])
    assert done['status'] == 'executed' and done['watch']['interval_seconds'] == 600
    with pytest.raises(OrgError):
        h.run('owner-token', intent='watch_channel', room_id='!bug:test', params={**params, 'enabled': 'yes'})


def test_journey_l3_terminal_dispatch_is_isolated_and_single_use(env):
    h = env.service.harness
    params = {'reason': 'BUG channel needs GitHub issue sync.', 'proposed_action': 'Add adapter and tests.'}
    card = h.run('owner-token', intent='develop_in_terminal', room_id='!bug:test', params=params)
    assert card['isolated_worktree'] is True and card['params']['terminal_slot'] == 'main-ai'
    confirmed = dict(intent='develop_in_terminal', confirmed=True, room_id='!bug:test', params=params,
                     confirmation=card['confirmation'])
    done = h.run('owner-token', **confirmed)
    assert done['status'] == 'dispatched_terminal' and 'isolated git worktree' in done['terminal_brief']
    assert done['escalation']['state'] == 'dispatched_terminal'
    with pytest.raises(OrgError) as exc:
        h.run('owner-token', **confirmed)
    assert exc.value.code == 'ALREADY_SUBMITTED'
    assert len(env.service.escalations.read_system('owner-token')['escalations']) == 1


def test_http_contract_matches_native_client_calls(env):
    http = client(env.service)
    h = headers()
    # HomeModel.runMainAIHarness: intent, confirmed=true, consent, optional room/channel/params.
    assert http.post(PATH, json={'intent': 'scan_channels', 'confirmed': True, 'consent': True},
                     headers={'Authorization': 'Bearer owner-token'}).status_code == 403
    assert http.get(PATH, headers=h).status_code == 405
    env.service.supervisor.upsert_watch('owner-token', '!bug:test', enabled=True, interval_seconds=600)
    scanned = http.post(PATH, json={'intent': 'scan_channels', 'confirmed': True, 'consent': True}, headers=h)
    assert scanned.status_code == 200
    body = scanned.get_json()
    assert body['status'] == 'executed' and body['summary'].startswith('Scanned 1 watched channel(s)')

    write = http.post(PATH, json={'intent': 'watch_channel', 'confirmed': True, 'consent': True, 'room_id': '!bug:test',
                                  'params': {'enabled': False}}, headers=h)
    # Definitive 409: the native client records no outcome and shows the action as not run.
    assert (write.status_code, write.get_json()['error']) == (409, 'CONFIRMATION_REQUIRED')
    for bad in ({'intent': 'unknown', 'consent': True}, {'intent': 'check_email', 'consent': True, 'confirmed': 'yes'},
                {'intent': 'check_email', 'consent': True, 'extra': 1}, {'intent': 'check_email', 'consent': False}):
        assert http.post(PATH, json=bad, headers=h).status_code == 400
