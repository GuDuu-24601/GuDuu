# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
import copy
from urllib.parse import unquote
from concurrent.futures import ThreadPoolExecutor
import pytest
from flask import Flask
from sqlalchemy import select
from guduu_node_org import schema
from guduu_node_org.service import OrgError
from guduu_node_org.channel_archive_policy import archive_power
from guduu_node_org.workspace_channel_archive import WorkspaceChannelArchive
from guduu_node_org.workspace_web import blueprint
from test_workspace import linked


@pytest.fixture
def archive(linked):
    associations, events, identity, joined, mxid, room, setup = linked
    events[0]['content']['room_version'] = '11'
    before = associations.inspect('test-token', room)
    associations.inspect('test-token', room, prepare=True, fingerprint=before['fingerprint'])
    channel = '!channel:node.test'
    events.append(dict(type='m.space.child', state_key=channel, content={'via': ['node.test']}, event_id='$link'))
    child = copy.deepcopy(events[:5])
    child[0]['content'] = {'room_version': '11', 'co.guduu.organization': room}
    child[2]['content']['events'] = {'m.reaction': 0, 'm.room.encrypted': 0, 'custom.message': -1, 'high.event': 1000}
    original = associations.verifier.transport
    writes, faults = [], set()
    def transport(path, token):
        if path.endswith('/state') and unquote(path.split('/')[2]) == channel:
            return copy.deepcopy(child)
        return original(path, token)
    def put(token, target, kind, content):
        assert token == 'test-token' and target == channel and kind == 'm.room.power_levels'
        writes.append(copy.deepcopy(content))
        if 'before' in faults:
            raise TimeoutError()
        child[2]['content'] = copy.deepcopy(content)
        child[2]['event_id'] = '$write' + str(len(writes))
        if 'after' in faults:
            raise TimeoutError()
    associations.verifier.transport = transport
    associations.verifier.put_state = put
    service = WorkspaceChannelArchive(associations)
    app = Flask(__name__); app.register_blueprint(blueprint(associations, origin='https://app.node.test'))
    return service, channel, child, writes, faults, linked, app.test_client()


def start(archive):
    service, channel, _, _, _, linked, _ = archive
    fingerprint = service.preview('test-token', linked[5], channel)['fingerprint']
    return service.archive('test-token', linked[5], channel, fingerprint)['record']


def test_archive_restores_exact_original_without_changing_members_history_or_users(archive):
    service, channel, child, writes, _, linked, _ = archive
    before = copy.deepcopy(child)
    row = start(archive)
    assert row['status'] == 'archived' and len(writes) == 1
    power = child[2]['content']
    assert power['events_default'] == 50 and power['events']['m.reaction'] == 50
    assert power['events']['high.event'] == 1000 and power['users'] == before[2]['content']['users']
    assert child[:2] + child[3:] == before[:2] + before[3:]
    restored = service.restore('test-token', linked[5], channel, row['id'])
    assert restored['record']['status'] == 'restored' and child[2]['content'] == before[2]['content']
    with linked[6][0].engine.connect() as conn:
        assert 'test-token' not in str(dict(conn.execute(select(schema.workspace_channel_archive)).mappings().one()))




@pytest.mark.parametrize('change', ['content', 'event_only'])
def test_restore_refuses_later_changes_even_when_content_was_changed_back(archive, change):
    service, channel, child, writes, _, linked, _ = archive
    row = start(archive)
    child[2]['event_id'] = '$later'
    if change == 'content': child[2]['content']['invite'] = 100
    with pytest.raises(OrgError, match='ARCHIVE_CONFLICT'):
        service.restore('test-token', linked[5], channel, row['id'])
    assert len(writes) == 1


@pytest.mark.parametrize('change', ['ordinary', 'left', 'other_owner', 'v12', 'space', 'unregistered', 'shared', 'governance'])
def test_invalid_scope_never_writes(archive, change):
    service, channel, child, writes, _, linked, _ = archive
    associations, events, identity, joined, mxid, room, setup = linked
    if change == 'ordinary': identity[0] = mxid(setup[2].subject)
    if change == 'left': child[3]['content']['membership'] = 'leave'
    if change == 'other_owner': child[0]['content']['co.guduu.organization'] = '!elsewhere:node.test'
    if change == 'v12': child[0]['content']['room_version'] = '12'
    if change == 'space': child[0]['content']['type'] = 'm.space'
    if change == 'unregistered': events[-1]['content'] = {}
    if change == 'shared': child.append(dict(type='m.space.parent', state_key='!other:node.test', content={'via':['node.test']}))
    if change == 'governance':
        from sqlalchemy import update
        result = setup[0].create(setup[1], name='Governed', request_id='archive-governance')
        with setup[0].engine.begin() as conn:
            conn.execute(update(schema.workspace_link).values(organization_id=result))
    with pytest.raises(OrgError): service.preview('test-token', room, channel)
    assert not writes


def test_preview_change_and_concurrent_confirmations_never_duplicate(archive):
    service, channel, child, writes, _, linked, _ = archive
    fingerprint = service.preview('test-token', linked[5], channel)['fingerprint']
    child[2]['event_id'] = '$changed'
    with pytest.raises(OrgError, match='ARCHIVE_CONFLICT'):
        service.archive('test-token', linked[5], channel, fingerprint)
    fingerprint = service.preview('test-token', linked[5], channel)['fingerprint']
    def run(_):
        try: return service.archive('test-token', linked[5], channel, fingerprint)['record']['status']
        except OrgError as error: return error.code
    with ThreadPoolExecutor(max_workers=2) as pool: results = list(pool.map(run, [1, 2]))
    assert len(writes) == 1 and results.count('archived') == 1


def test_restore_lost_response_is_inspected_not_replayed(archive):
    service, channel, _, writes, faults, linked, _ = archive
    row = start(archive); faults.add('after')
    assert service.restore('test-token', linked[5], channel, row['id'])['record']['status'] == 'restore_uncertain'
    assert service.inspect('test-token', linked[5], channel, row['id'])['record']['status'] == 'restored'
    assert len(writes) == 2


@pytest.mark.parametrize('value', [True, '50', 1.5, 2**53, -(2**53)])
def test_invalid_power_numbers_rejected(value):
    with pytest.raises(OrgError): archive_power({'users': {'@a:x':100}, 'events': {'custom':value}}, '@a:x')


def test_policy_preserves_higher_restrictions_and_does_not_mutate_input():
    power = {'users': {'@a:x':100}, 'events_default':70, 'state_default':60, 'events': {'m.room.power_levels':80, 'custom':0}, 'invite':0, 'custom_metadata': {'x':1}}
    before = copy.deepcopy(power); result = archive_power(power, '@a:x')
    assert result['events_default'] == result['state_default'] == result['events']['custom'] == 80
    assert result['invite'] == 0 and result['custom_metadata'] == {'x':1} and power == before




def test_crash_after_external_write_retains_intent_for_new_service_instance(archive):
    service, channel, child, writes, _, linked, _ = archive
    put = service.verifier.put_state
    def crash(*args):
        put(*args)
        raise SystemExit('simulated process loss')
    service.verifier.put_state = crash
    with pytest.raises(SystemExit): start(archive)
    restarted = WorkspaceChannelArchive(service.associations)
    row = restarted.read('test-token', linked[5], channel)['record']
    assert row['status'] == 'archive_uncertain'
    assert restarted.inspect('test-token', linked[5], channel, row['id'])['record']['status'] == 'archived'
    assert len(writes) == 1


def test_prewrite_authority_loss_stops_without_external_effect(archive):
    service, channel, child, writes, _, linked, _ = archive
    original = service._write
    def revoke(*args, **kwargs):
        child[2]['content']['users'][linked[2][0]] = 0
        return original(*args, **kwargs)
    service._write = revoke
    row = start(archive)
    assert row['status'] == 'cancelled' and not writes


def test_read_is_admin_only_and_does_not_write_audit(archive):
    service, channel, _, _, _, linked, _ = archive
    start(archive); linked[2][0] = linked[4](linked[6][2].subject)
    with pytest.raises(OrgError, match='FORBIDDEN'): service.read('test-token', linked[5], channel)


def test_restore_preview_is_readonly_and_restore_rechecks_later_changes(archive):
    service, channel, child, writes, _, linked, _ = archive
    row = start(archive)
    assert service.preview_restore('test-token', linked[5], channel)['record'] == row
    assert len(writes) == 1
    child[2]['event_id'] = '$later'
    with pytest.raises(OrgError, match='ARCHIVE_CONFLICT'):
        service.restore('test-token', linked[5], channel, row['id'])
    with pytest.raises(OrgError, match='ARCHIVE_CONFLICT'):
        service.preview_restore('test-token', linked[5], channel)
    assert len(writes) == 1




def delegated_archive(archive, power=True):
    from guduu_node_org.workspace_admin_roles import WorkspaceAdminRoles
    service, channel, child, writes, faults, linked, client = archive
    roles = WorkspaceAdminRoles(linked[0]); member = linked[6][2].subject
    identifier = 'd' * 32
    role = roles.save('test-token', linked[5], identifier, '', dict(name='Channel archivist',
        permissions=['channels.archive'], members=[member], targets='all'))
    if power: child[2]['content']['users'][linked[4](member)] = 100
    linked[2][0] = linked[4](member)
    return roles, role


def test_delegated_channel_admin_archives_and_restores_without_org_powers(archive):
    delegated_archive(archive)
    service, channel, child, writes, _, linked, _ = archive
    original = copy.deepcopy(child[2]['content'])
    assert not service.verifier.verify('test-token', linked[5])['manager']
    row = start(archive)
    assert row['status'] == 'archived'
    assert service.read('test-token', linked[5], channel)['record'] == row
    assert service.preview_restore('test-token', linked[5], channel)['record'] == row
    assert service.restore('test-token', linked[5], channel, row['id'])['record']['status'] == 'restored'
    assert len(writes) == 2 and child[2]['content'] == original
    with pytest.raises(OrgError, match='FORBIDDEN'): service._manager('test-token', linked[5])


@pytest.mark.parametrize('change', ['no_channel_power', 'left_channel', 'left_org', 'rejoin', 'role_deleted', 'org_power_changed', 'other_owner'])
def test_delegated_archive_rechecks_role_membership_scope_and_real_channel_power(archive, change):
    roles, role = delegated_archive(archive, power=change != 'no_channel_power')
    service, channel, child, writes, _, linked, _ = archive
    if change == 'left_channel': child[4]['content']['membership'] = 'leave'
    if change == 'left_org': linked[1][4]['content']['membership'] = 'leave'
    if change == 'rejoin': linked[1][4]['event_id'] = '$rejoined'
    if change == 'org_power_changed': linked[1][2]['event_id'] = '$changed'
    if change == 'other_owner': child[0]['content']['co.guduu.organization'] = '!other:node.test'
    if change == 'role_deleted':
        member = linked[2][0]; linked[2][0] = linked[4](linked[6][1].subject)
        roles.save('test-token', linked[5], role['id'], role['revision'], None)
        linked[2][0] = member
    for operation in (service.read, service.preview, service.preview_restore):
        with pytest.raises(OrgError): operation('test-token', linked[5], channel)
    assert not writes


def test_delegation_revoked_between_preview_and_confirm_never_writes(archive):
    roles, role = delegated_archive(archive)
    service, channel, _, writes, _, linked, _ = archive
    fingerprint = service.preview('test-token', linked[5], channel)['fingerprint']
    member = linked[2][0]; linked[2][0] = linked[4](linked[6][1].subject)
    roles.save('test-token', linked[5], role['id'], role['revision'], None); linked[2][0] = member
    with pytest.raises(OrgError, match='FORBIDDEN'): service.archive('test-token', linked[5], channel, fingerprint)
    assert not writes


