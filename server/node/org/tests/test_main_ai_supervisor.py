# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Main AI supervisor: watches, deterministic scans, attention inbox, policy and HTTP contract."""
import json
import pytest
from sqlalchemy import insert

from guduu_node_org.channel_ai_agent_schema import jobs
from guduu_node_org.channel_ai_schema import turns
from guduu_node_org.main_ai_broker import MainAIBroker
from guduu_node_org.main_ai_escalations import MainAIEscalations
from guduu_node_org.main_ai_supervisor import MainAISupervisor
from guduu_node_org.service import OrgError
from main_ai_control_support import client, environment, headers, snapshot

PATH = '/organizations/api/v1/workspace/main-ai-supervisor'
OWNER = {'guduu1owner': ['$join-guduu1owner']}


@pytest.fixture
def env():
    env = environment(install=('supervisor',))
    env.membership.set('owner-token', '!mail:test', snapshot('guduu1owner', 'fp-mail'))
    env.membership.set('owner-token', '!bug:test', snapshot('guduu1owner', 'fp-bug'))
    env.membership.set('other-token', '!mail:test', snapshot('guduu1other', 'fp-other', manager=False))
    env.service.escalations = MainAIEscalations(env.service)
    env.service.broker = MainAIBroker(env.service)
    env.service.supervisor = MainAISupervisor(env.service)
    c = env.c
    with env.engine.begin() as conn:
        job = dict(**c.values('!bug:test', '!bug:test'), id='a' * 32, actor='guduu1owner', binding='fp-bug',
                   state='delivered', version='b' * 32, updated_at=1000)
        conn.execute(insert(jobs).values(**job, document=c.seal(job, dict(
            audience=OWNER, reason='Bug triage report ready.', plan={'goal': 'Triage crash'}, token='secret-token'))))
        for seq, audience, text in ((1, OWNER, 'Desktop app crashes when syncing'),
                                    (2, {'guduu1x': ['$x']}, 'private to someone else')):
            turn = dict(**c.values('!bug:test', '!bug:test'), id=f'{seq:032x}', sequence=seq, actor='guduu1owner',
                        binding='fp-bug', audience=json.dumps(audience), status='succeeded', model='m',
                        model_revision='r', created_at=1000)
            conn.execute(insert(turns).values(**turn, document=c.seal(turn, {'text': text})))
    return env


def test_scan_builds_briefing_from_watched_channels_and_adapters_without_duplicates(env):
    sup, esc = env.service.supervisor, env.service.escalations
    calls = []

    def email(room, actor):
        calls.append((room, actor))
        return [dict(category='email', priority='urgent', title='Contract signature requested',
                     summary='Client asked to confirm terms.', external_ref='imap:uid:9001')]
    sup.register_adapter('connector.email', email)
    sup.upsert_watch('owner-token', '!mail:test', source_type='connector.email', enabled=True,
                     interval_seconds=300, label='Email Watch')
    sup.upsert_watch('owner-token', '!bug:test', source_type='channel_state', enabled=True,
                     interval_seconds=600, label='BUG Channel')
    esc.create('owner-token', '!bug:test', capability='system.capability_gap', request_kind='develop',
               scope='system', reason='Needs automatic issue links.')

    view = sup.scan_now('owner-token')
    brief = view['briefing']
    # email + L3 escalation + delivered task + one visible new turn
    assert (brief['watched_count'], brief['open_count'], brief['urgent_count']) == (2, 4, 2)
    assert 'Contract signature requested' in brief['discuss_prompt'] and 'system.capability_gap' in brief['discuss_prompt']
    text = json.dumps(view)
    assert 'Desktop app crashes' in text and 'private to someone else' not in text and 'secret-token' not in text
    assert calls == [('!mail:test', 'guduu1owner')]
    assert sup.scan_now('owner-token')['briefing']['open_count'] == 4


def test_scans_recheck_live_membership_and_skip_channels_the_caller_left(env):
    sup = env.service.supervisor
    sup.upsert_watch('owner-token', '!bug:test', enabled=True, interval_seconds=600)
    env.membership.drop('owner-token', '!bug:test')
    view = sup.scan_now('owner-token')
    assert view['watches'] == [] and view['attention'] == []
    with pytest.raises(OrgError):
        sup.scan_now('owner-token', '!bug:test')
    # Rejoining yields a new fingerprint; the old watch and items stay hidden.
    env.membership.set('owner-token', '!bug:test', snapshot('guduu1owner', 'fp-bug-2'))
    assert sup.read_system('owner-token')['watches'] == []
    with pytest.raises(OrgError) as exc:
        sup.scan_now('owner-token', '!bug:test')
    assert exc.value.status == 404


def test_items_snooze_wake_and_stay_private_to_the_account(env):
    sup = env.service.supervisor
    sup.upsert_watch('owner-token', '!mail:test', source_type='connector.email', enabled=True, interval_seconds=300)
    item = sup.ingest_signal('owner-token', '!mail:test', category='email', priority='action_needed',
                             title='Renewal notice', summary='Domain renews in 3 days.', external_ref='mail:42')
    snoozed = sup.act_on_item('owner-token', '!mail:test', item['id'], 'snooze', snooze_seconds=300)
    assert (snoozed['state'], snoozed['snooze_until']) == ('snoozed', 1300)
    env.now[0] = 1300
    assert sup.read_channel('owner-token', '!mail:test')['attention'][0]['state'] == 'open'
    sup.scan_now('owner-token', '!mail:test')
    assert sup.read_channel('owner-token', '!mail:test')['watch']['next_check_at'] == 1600
    other = sup.read_system('other-token')
    assert other['watches'] == [] and other['attention'] == []
    with pytest.raises(OrgError):
        sup.act_on_item('other-token', '!mail:test', item['id'], 'handle')


def test_policy_updates_keep_l3_invariants_and_are_account_scoped(env):
    sup = env.service.supervisor
    updated = sup.update_policy('owner-token', {'auto_broker_l1': False, 'proactive_briefings': True})
    assert updated['auto_broker_l1'] is False and updated['l3_isolated_worktree_required'] is True
    for bad in ({'l3_isolated_worktree_required': False}, {'auto_broker_l1': 1}, {}):
        with pytest.raises(OrgError):
            sup.update_policy('owner-token', bad)
    assert sup.read_system('other-token')['policy']['auto_broker_l1'] is True


def test_http_contract_matches_native_client_calls(env):
    http = client(env.service)
    h = headers()
    assert http.get(PATH, query_string={'scope': 'system'}).status_code == 401
    assert http.get(PATH, query_string={'scope': 'system'}, headers={**h, 'Origin': 'https://evil.test'}).status_code == 403
    assert http.post(PATH, json={'action': 'scan_now', 'consent': False}, headers=h).status_code == 400

    system = http.get(PATH, query_string={'scope': 'system'}, headers=h).get_json()
    assert {'policy', 'watches', 'attention', 'briefing'} <= set(system)
    assert {'open_count', 'urgent_count', 'watched_count', 'highlights', 'discuss_prompt'} <= set(system['briefing'])

    # HomeModel.upsertChannelWatch
    watch = http.post(PATH, json={'action': 'watch_upsert', 'consent': True, 'room_id': '!bug:test',
                                  'source_type': 'channel_state', 'enabled': True, 'interval_seconds': 900,
                                  'label': 'BUG', 'view': 'system'}, headers=h).get_json()
    assert watch['watch']['enabled'] is True and watch['system']['watches'][0]['room_id'] == '!bug:test'
    # HomeModel.scanSupervisorNow returns the system view itself.
    scanned = http.post(PATH, json={'action': 'scan_now', 'consent': True}, headers=h).get_json()
    assert scanned['ring'] == 'system' and scanned['briefing']['open_count'] == 2
    item = next(i for i in scanned['attention'] if i['category'] == 'task_delivered')
    # HomeModel.actOnAttentionItem (snooze sends snooze_seconds)
    snoozed = http.post(PATH, json={'action': 'item_action', 'consent': True, 'room_id': '!bug:test',
                                    'item_id': item['id'], 'item_action': 'snooze', 'snooze_seconds': 3600,
                                    'view': 'system'}, headers=h).get_json()
    assert snoozed['item']['state'] == 'snoozed' and snoozed['system']['briefing']['open_count'] == 1
    # HomeModel.updateAutonomyPolicy
    policy = http.post(PATH, json={'action': 'policy_update', 'consent': True,
                                   'policy': {'allow_channel_grants_l2': False}}, headers=h).get_json()
    assert policy['policy']['allow_channel_grants_l2'] is False and policy['system']['policy'] == policy['policy']
    assert http.post(PATH, json={'action': 'policy_update', 'consent': True, 'policy': {'x': True}},
                     headers=h).status_code == 400
    denied = http.post(PATH, json={'action': 'watch_upsert', 'consent': True, 'room_id': '!mail:test',
                                   'source_type': 'channel_state', 'enabled': True, 'interval_seconds': 900},
                       headers=headers('other-token'))
    assert denied.status_code == 403


def test_http_reports_unavailable_without_tables():
    bare = environment(install=())
    bare.service.supervisor = MainAISupervisor(bare.service)
    response = client(bare.service).get(PATH, query_string={'scope': 'system'}, headers=headers())
    assert (response.status_code, response.get_json()['error']) == (503, 'SUPERVISOR_UNAVAILABLE')


def test_two_managers_keep_separate_watches_on_the_same_channel(env):
    sup = env.service.supervisor
    members = {'guduu1owner': dict(bindings=['$a'], name='o'), 'guduu1other': dict(bindings=['$b'], name='x')}
    env.membership.set('owner-token', '!team:test', snapshot('guduu1owner', 'fp-team-o', members=members))
    env.membership.set('other-token', '!team:test', snapshot('guduu1other', 'fp-team-x', members=members))
    sup.upsert_watch('owner-token', '!team:test', enabled=True, interval_seconds=300, label='Owner watch')
    sup.upsert_watch('other-token', '!team:test', enabled=False, interval_seconds=900, label='Other watch')
    owner = sup.read_channel('owner-token', '!team:test')['watch']
    other = sup.read_channel('other-token', '!team:test')['watch']
    assert (owner['label'], owner['enabled'], owner['interval_seconds']) == ('Owner watch', True, 300)
    assert (other['label'], other['enabled'], other['interval_seconds']) == ('Other watch', False, 900)
    env.now[0] += 50
    sup.scan_now('owner-token', '!team:test')
    assert sup.read_channel('other-token', '!team:test')['watch']['last_checked_at'] is None
    assert [w['label'] for w in sup.read_system('owner-token')['watches']] == ['Owner watch']
