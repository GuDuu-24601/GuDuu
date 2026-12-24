# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
import copy
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import Mock
import pytest
from flask import Flask
from sqlalchemy import func, insert, select
from guduu_node_org import schema
from guduu_node_org.service import OrgError
from guduu_node_org.workspace_invite_codes import WorkspaceInviteCodes
from guduu_node_org.workspace_web import blueprint
from test_workspace import linked


@pytest.fixture
def codes(linked):
    associations, events, identity, joined, mxid, room, setup = linked
    events[0]['content']['room_version'] = '11'
    before = associations.inspect('test-token', room)
    associations.inspect('test-token', room, prepare=True, fingerprint=before['fingerprint'])
    manager = WorkspaceInviteCodes(associations)
    def invite(token, target_room, target):
        assert token == 'test-token' and target_room == room
        events.append({'type': 'm.room.member', 'state_key': mxid(target), 'event_id': '$invited', 'content': {'membership': 'invite'}})
    associations.verifier.invite_member = Mock(side_effect=invite)
    # Applicant-owned account data, keyed by the session's own user ID.
    accounts = {}
    def read(token, user, kind):
        return copy.deepcopy(accounts.get((user, kind)))
    def write(token, user, kind, content):
        accounts[(user, kind)] = copy.deepcopy(content)
    associations.verifier.read_account_data = Mock(side_effect=read)
    associations.verifier.write_account_data = Mock(side_effect=write)
    associations.verifier.accounts = accounts
    return manager, linked


def applicant(linked):
    _, _, identity, joined, mxid, _, setup = linked
    identity[0] = mxid(setup[3].subject); joined[0] = []


def owner(linked):
    _, _, identity, joined, mxid, room, setup = linked
    identity[0] = mxid(setup[1].subject); joined[0] = [room]


def application(codes):
    manager, linked = codes; room = linked[5]
    code = manager.create('test-token', room, 3600, 10)
    applicant(linked)
    request = manager.apply('test-token', code['code'], submit=True)['application']
    owner(linked)
    return code, request


def test_code_preview_submit_and_approval_do_not_auto_join_or_store_tokens(codes):
    manager, linked = codes; associations, events, _, _, _, room, setup = linked
    initial = copy.deepcopy(events)
    code = manager.create('test-token', room, 3600, 2)
    assert len(code['code']) == 43 and 'digest' not in code
    assert 'code' not in manager.listing('test-token', room)['codes'][0]
    applicant(linked)
    preview = manager.apply('test-token', code['code'])
    assert preview['available'] and preview['application'] is None and events == initial
    request = manager.apply('test-token', code['code'], submit=True)['application']
    assert request['status'] == 'pending' and request['applicant'] == setup[3].subject
    assert manager.apply('test-token', code['code'], submit=True)['application'] == request
    assert events == initial
    owner(linked)
    result = manager.review('test-token', room, request['id'], 'approve')
    assert result['status'] == 'invited'
    assert events[-1]['content']['membership'] == 'invite'
    assert manager.review('test-token', room, request['id'], 'approve') == result
    assert associations.verifier.invite_member.call_count == 1
    with setup[0].engine.connect() as conn:
        row = dict(conn.execute(select(schema.workspace_invite_code)).mappings().one())
        assert row['used'] == 1 and row['digest'] != code['code']
        assert code['code'] not in str(row) and 'test-token' not in str(row)
        assert 'test-token' not in str(dict(conn.execute(select(schema.workspace_join_application)).mappings().one()))


@pytest.mark.parametrize('case', ['expired', 'revoked', 'invalid', 'other_namespace'])
def test_unavailable_codes_do_not_create_applications(codes, case):
    manager, linked = codes; room = linked[5]; setup = linked[6]
    code = manager.create('test-token', room, 3600, 10)
    if case == 'expired': setup[6][0] += 3600
    if case == 'revoked': manager.revoke('test-token', room, code['id'])
    if case == 'invalid': code['code'] = 'x' * 43
    if case == 'other_namespace': manager.service.namespace = 'another-node'
    applicant(linked)
    with pytest.raises(OrgError, match='APPLICATION_CODE_INVALID'):
        manager.apply('test-token', code['code'], submit=True)
    with setup[0].engine.connect() as conn:
        assert conn.scalar(select(func.count()).select_from(schema.workspace_join_application)) == 0


def test_expiry_and_revocation_do_not_erase_already_submitted_reviews(codes):
    manager, linked = codes; code, request = application(codes); room = linked[5]
    manager.revoke('test-token', room, code['id']); linked[6][6][0] += 3600
    assert manager.listing('test-token', room)['applications'][0]['id'] == request['id']
    assert manager.review('test-token', room, request['id'], 'approve')['status'] == 'invited'


def test_rejection_is_durable_and_never_invites_or_consumes_capacity_twice(codes):
    manager, linked = codes; code, request = application(codes); room = linked[5]
    result = manager.review('test-token', room, request['id'], 'reject')
    assert result['status'] == 'rejected'
    applicant(linked)
    assert manager.apply('test-token', code['code'], submit=True)['application'] == result
    owner(linked)
    assert manager.review('test-token', room, request['id'], 'approve')['status'] == 'rejected'
    linked[0].verifier.invite_member.assert_not_called()


@pytest.mark.parametrize('case', ['ordinary', 'lost_membership', 'invite_power', 'version', 'governance'])
def test_admin_boundary_refuses_code_creation_and_review(codes, case):
    manager, linked = codes; _, events, identity, joined, mxid, room, setup = linked
    _, request = application(codes)
    if case == 'ordinary': identity[0] = mxid(setup[2].subject)
    if case == 'lost_membership': joined[0] = []
    if case == 'invite_power': events[2]['content']['invite'] = 101
    if case == 'version': events[0]['content']['room_version'] = '12'
    if case == 'governance':
        with setup[0].engine.begin() as conn:
            link = conn.execute(select(schema.workspace_link)).mappings().one()
            conn.execute(insert(schema.organization).values(namespace=setup[0].namespace, id=link['organization_id'], name='Independent', creator=setup[1].subject, request_id='governance', request_digest='x', status='active', revision=1, created_at=0))
    with pytest.raises(OrgError): manager.create('test-token', room, 3600, 10)
    with pytest.raises(OrgError): manager.review('test-token', room, request['id'], 'approve')
    linked[0].verifier.invite_member.assert_not_called()


def test_joined_accounts_and_non_persons_cannot_submit(codes):
    manager, linked = codes; code = manager.create('test-token', linked[5], 3600, 10)
    with pytest.raises(OrgError, match='APPLICATION_ALREADY_JOINED'): manager.apply('test-token', code['code'], submit=True)
    linked[2][0] = linked[4](linked[6][4]); linked[3][0] = []
    with pytest.raises(OrgError, match='IDENTITY_UNAVAILABLE'): manager.apply('test-token', code['code'], submit=True)


def test_concurrent_same_applicant_submits_once(codes):
    manager, linked = codes; code = manager.create('test-token', linked[5], 3600, 1); applicant(linked)
    with ThreadPoolExecutor(max_workers=2) as pool:
        rows = list(pool.map(lambda _: manager.apply('test-token', code['code'], submit=True), range(2)))
    assert rows[0]['application']['id'] == rows[1]['application']['id']
    with linked[6][0].engine.connect() as conn:
        assert conn.scalar(select(schema.workspace_invite_code.c.used)) == 1
        assert conn.scalar(select(func.count()).select_from(schema.workspace_join_application)) == 1


def test_capacity_is_serialized_for_different_applicants(codes):
    manager, linked = codes; code = manager.create('test-token', linked[5], 3600, 1)
    manager.verifier.account = lambda token: {'a': linked[6][2].subject, 'b': linked[6][3].subject}[token]
    manager.verifier.transport = lambda path, token: {'joined_rooms': []}
    def submit(token):
        try: return manager.apply(token, code['code'], submit=True)['application']['status']
        except OrgError as error: return error.code
    with ThreadPoolExecutor(max_workers=2) as pool: results = list(pool.map(submit, ['a', 'b']))
    assert sorted(results) == ['APPLICATION_LIMIT', 'pending']


def test_lost_response_is_uncertain_and_inspection_never_replays_invitation(codes):
    manager, linked = codes; _, request = application(codes); room = linked[5]
    invite = linked[0].verifier.invite_member.side_effect
    def lost(*args):
        invite(*args)
        raise OrgError('WORKSPACE_UNAVAILABLE', 503)
    linked[0].verifier.invite_member.side_effect = lost
    assert manager.review('test-token', room, request['id'], 'approve')['status'] == 'uncertain'
    assert manager.review('test-token', room, request['id'], 'inspect')['status'] == 'invited'
    assert linked[0].verifier.invite_member.call_count == 1


def test_crash_after_intent_is_durable_and_never_replayed(codes):
    manager, linked = codes; _, request = application(codes); room = linked[5]
    linked[0].verifier.invite_member.side_effect = RuntimeError('crash before response')
    with pytest.raises(RuntimeError): manager.review('test-token', room, request['id'], 'approve')
    assert manager.listing('test-token', room)['applications'][0]['status'] == 'inviting'
    assert manager.review('test-token', room, request['id'], 'approve')['status'] == 'uncertain'
    assert linked[0].verifier.invite_member.call_count == 1
    with pytest.raises(OrgError, match='APPLICATION_UNCERTAIN'): manager.review('test-token', room, request['id'], 'reject')


@pytest.mark.parametrize('seconds,capacity', [(True, 1), (3600, True), (0, 1), (3600, 0), (3600, 101)])
def test_invalid_code_limits_rejected(codes, seconds, capacity):
    manager, linked = codes
    with pytest.raises(OrgError, match='INVALID_REQUEST'): manager.create('test-token', linked[5], seconds, capacity)


def test_http_bearer_origin_strict_fields_and_no_store(codes):
    manager, linked = codes; room = linked[5]
    app = Flask(__name__); app.register_blueprint(blueprint(linked[0], origin='https://app.test'))
    client = app.test_client(); path = '/organizations/api/v1/workspace/invite-codes'
    body = dict(room_id=room, action='create', seconds=3600, capacity=2, consent=True)
    assert client.post(path, json=body).status_code == 401
    assert client.post(path, json=body, headers={'Authorization': 'Bearer test-token'}).status_code == 403
    headers = {'Authorization': 'Bearer test-token', 'Origin': 'https://app.test'}
    assert client.post(path, json={**body, 'actor': 'injected'}, headers=headers).status_code == 400
    response = client.post(path, json=body, headers=headers)
    assert response.status_code == 200 and response.headers['Cache-Control'] == 'no-store'
    code = response.json['code']; applicant(linked)
    submit = '/organizations/api/v1/workspace/join-applications'
    result = client.post(submit, json={'action': 'submit', 'code': code, 'consent': True}, headers=headers)
    assert result.status_code == 200 and result.json['application']['status'] == 'pending'
    assert client.get(path, query_string={'room_id': room}, headers=headers).status_code == 403
    owner(linked)
    response = client.get(path, query_string={'room_id': room}, headers=headers)
    assert response.status_code == 200 and 'code' not in response.json['codes'][0] and 'digest' not in response.json['codes'][0]
    with linked[6][0].engine.connect() as conn:
        rows = list(conn.execute(select(schema.workspace_audit)).mappings())
        assert rows[0]['action'] == 'invite_code.create' and code not in str(rows)


def test_expiry_during_membership_check_never_commits_application(codes):
    manager, linked = codes
    code = manager.create('test-token', linked[5], 3600, 1); applicant(linked)
    transport = manager.verifier.transport
    def slow(path, token):
        result = transport(path, token)
        if path == '/joined_rooms': linked[6][6][0] += 3600
        return result
    manager.verifier.transport = slow
    with pytest.raises(OrgError, match='APPLICATION_CODE_INVALID'):
        manager.apply('test-token', code['code'], submit=True)
    with linked[6][0].engine.connect() as conn:
        assert conn.scalar(select(func.count()).select_from(schema.workspace_join_application)) == 0
        assert conn.scalar(select(schema.workspace_invite_code.c.used)) == 0


def test_banned_applicant_never_receives_invitation(codes):
    manager, linked = codes; _, request = application(codes)
    linked[1].append({'type': 'm.room.member', 'state_key': linked[4](request['applicant']), 'content': {'membership': 'ban'}})
    with pytest.raises(OrgError, match='APPLICATION_BANNED'):
        manager.review('test-token', linked[5], request['id'], 'approve')
    manager.verifier.invite_member.assert_not_called()
    assert manager.listing('test-token', linked[5])['applications'][0]['status'] == 'pending'


def test_demotion_between_identity_check_and_fresh_state_blocks_write(codes):
    manager, linked = codes; _, request = application(codes)
    verify = manager.verifier.verify
    def demoted(*args):
        result = verify(*args)
        linked[1][2]['content']['users'][linked[4](linked[6][1].subject)] = 0
        return result
    manager.verifier.verify = demoted
    with pytest.raises(OrgError, match='FORBIDDEN'):
        manager.review('test-token', linked[5], request['id'], 'approve')
    manager.verifier.invite_member.assert_not_called()


def test_active_code_limit_and_revoke_releases_slot(codes):
    manager, linked = codes; room = linked[5]
    rows = [manager.create('test-token', room, 3600, 1) for _ in range(20)]
    with pytest.raises(OrgError, match='APPLICATION_LIMIT'):
        manager.create('test-token', room, 3600, 1)
    manager.revoke('test-token', room, rows[0]['id'])
    assert manager.create('test-token', room, 3600, 1)['status'] == 'active'


def grant_reviewer(codes):
    from guduu_node_org.workspace_admin_roles import WorkspaceAdminRoles
    manager, linked = codes
    associations, events, identity, joined, mxid, room, setup = linked
    roles = WorkspaceAdminRoles(associations)
    definition = {'name': 'Applications reviewer', 'permissions': ['applications.review'], 'members': [setup[2].subject], 'targets': 'all'}
    receipt = roles.save('test-token', room, 'd' * 32, '', definition)
    identity[0] = mxid(setup[2].subject)
    return roles, receipt, definition


def test_delegated_reviewer_can_review_but_not_manage_codes_or_roles(codes):
    manager, linked = codes; code, request = application(codes); room = linked[5]
    roles, receipt, definition = grant_reviewer(codes)
    assert manager.listing('test-token', room)['applications'][0]['id'] == request['id']
    for call in (lambda: manager.create('test-token', room, 3600, 2), lambda: manager.revoke('test-token', room, code['id']),
                 lambda: roles.save('test-token', room, 'd' * 32, receipt['revision'], definition)):
        with pytest.raises(OrgError, match='FORBIDDEN'): call()
    assert manager.review('test-token', room, request['id'], 'approve')['status'] == 'invited'
    linked[0].verifier.invite_member.assert_called_once()


def test_review_role_requires_organization_scope(codes):
    from guduu_node_org.workspace_admin_roles import WorkspaceAdminRoles
    _, linked = codes; roles = WorkspaceAdminRoles(linked[0])
    with pytest.raises(OrgError, match='INVALID_REQUEST'):
        roles.save('test-token', linked[5], 'd' * 32, '', {'name': 'Invalid scoped review', 'permissions': ['applications.review'], 'members': [linked[6][2].subject], 'targets': [linked[6][2].subject]})


@pytest.mark.parametrize('change', ['revoke', 'rejoin', 'powers', 'invite_threshold'])
def test_delegated_review_rechecks_role_and_actual_invite_permission(codes, change):
    manager, linked = codes; _, request = application(codes); room = linked[5]
    # Grant a role against a state where upstream invitations require administrator power.
    if change == 'invite_threshold': linked[1][2]['content']['invite'] = 50
    roles, receipt, _ = grant_reviewer(codes)
    if change == 'revoke':
        owner(linked); roles.save('test-token', room, 'd' * 32, receipt['revision'], None); linked[2][0] = linked[4](linked[6][2].subject)
    if change == 'rejoin': linked[1][4]['event_id'] = '$rejoined-reviewer'
    if change == 'powers': linked[1][2]['event_id'] = '$new-permissions'
    with pytest.raises(OrgError, match='FORBIDDEN'): manager.review('test-token', room, request['id'], 'approve')
    linked[0].verifier.invite_member.assert_not_called()
    if change == 'invite_threshold':
        # Local rejection needs role authority, not permission to send an invitation.
        assert manager.review('test-token', room, request['id'], 'reject')['status'] == 'rejected'


def test_review_role_revoked_after_intent_never_invites(codes):
    manager, linked = codes; _, request = application(codes); room = linked[5]
    roles, receipt, _ = grant_reviewer(codes); original = manager._finish
    def revoke_after_intent(conn, scope, row, status, actor):
        value = original(conn, scope, row, status, actor)
        if status == 'inviting':
            # Simulate a role becoming invalid before the external-write phase.
            linked[1][4]['event_id'] = '$reviewer-rejoined'
        return value
    manager._finish = revoke_after_intent
    with pytest.raises(OrgError, match='FORBIDDEN'): manager.review('test-token', room, request['id'], 'approve')
    linked[0].verifier.invite_member.assert_not_called()


def test_delegated_review_http_records_actor_and_denies_revoked_access(codes):
    manager, linked = codes; _, pending = application(codes); room = linked[5]
    roles, receipt, _ = grant_reviewer(codes)
    app = Flask(__name__); app.register_blueprint(blueprint(linked[0], origin='https://app.test')); client = app.test_client()
    headers = {'Authorization': 'Bearer test-token', 'Origin': 'https://app.test'}
    path = '/organizations/api/v1/workspace/join-applications'
    body = {'room_id': room, 'id': pending['id'], 'action': 'reject', 'consent': True}
    assert client.post(path, headers={'Authorization': headers['Authorization']}, json=body).status_code == 403
    response = client.post(path, headers=headers, json=body)
    assert response.status_code == 200 and response.json['reviewed_by'] == linked[6][2].subject
    owner(linked); roles.save('test-token', room, 'd' * 32, receipt['revision'], None); linked[2][0] = linked[4](linked[6][2].subject)
    assert client.get('/organizations/api/v1/workspace/invite-codes', headers=headers, query_string={'room_id': room}).status_code == 403
    assert client.post(path, headers=headers, json=body).status_code == 403


CONSENT = 'co.guduu.invite.consent.v1'


def test_submit_records_consent_for_exactly_this_space_with_applicant_session(codes):
    manager, linked = codes; _, _, identity, _, mxid, room, setup = linked
    code = manager.create('test-token', room, 3600, 10)
    applicant(linked)
    manager.apply('test-token', code['code'])
    assert linked[0].verifier.write_account_data.call_count == 0  # Preview writes nothing.
    manager.apply('test-token', code['code'], submit=True)
    now = int(setup[6][0])
    user = mxid(setup[3].subject)
    assert linked[0].verifier.accounts == {(user, CONSENT): {'version': 1, 'rooms': {room: (now + 14 * 86400) * 1000}}}
    linked[0].verifier.write_account_data.assert_called_once()
    # Same session and user that /account/whoami resolved; never a reviewer or admin identity.
    assert identity[0] == user
    assert linked[0].verifier.read_account_data.call_args.args == ('test-token', user, CONSENT)
    assert linked[0].verifier.write_account_data.call_args.args[:3] == ('test-token', user, CONSENT)
    manager.apply('test-token', code['code'], submit=True)  # An existing application is not rewritten.
    assert linked[0].verifier.write_account_data.call_count == 1


def test_closed_privacy_applicant_approval_succeeds_with_own_consent(codes):
    manager, linked = codes; events, mxid, room, setup = linked[1], linked[4], linked[5], linked[6]
    verifier = linked[0].verifier
    def privacy_gate(token, target_room, target):
        # Mirrors the homeserver rule: a closed-privacy stranger needs the
        # invitee's own unexpired consent naming exactly this room.
        consent = verifier.accounts.get((mxid(target), CONSENT), {}).get('rooms', {})
        if not consent.get(target_room, 0) > setup[6][0] * 1000:
            raise OrgError('APPLICATION_INVITE_FAILED', 409)
        events.append({'type': 'm.room.member', 'state_key': mxid(target), 'event_id': '$invited', 'content': {'membership': 'invite'}})
    verifier.invite_member.side_effect = privacy_gate
    _, request = application(codes)
    assert manager.review('test-token', room, request['id'], 'approve')['status'] == 'invited'
    # Without consent (the previous behaviour) the same approval stays uncertain.
    verifier.accounts.clear(); events.pop()
    with setup[0].engine.begin() as conn:
        conn.execute(schema.workspace_join_application.update().values(status='pending'))
    assert manager.review('test-token', room, request['id'], 'approve')['status'] == 'uncertain'


def test_consent_is_bounded_and_prunes_expired_and_malformed_entries(codes):
    manager, linked = codes; _, _, identity, _, mxid, room, setup = linked
    code = manager.create('test-token', room, 3600, 10)
    applicant(linked)
    user = mxid(setup[3].subject)
    now_ms = int(setup[6][0]) * 1000
    rooms = {'!old%02d:node.test' % i: now_ms + (i + 1) * 1000 for i in range(20)}
    rooms.update({'!expired:node.test': now_ms - 1, '!bad:node.test': 'x', 'not-a-room': now_ms + 5000,
                  '!far:node.test': now_ms + 15 * 86400 * 1000, room: now_ms + 1})
    linked[0].verifier.accounts[(user, CONSENT)] = {'version': 1, 'rooms': rooms}
    manager.apply('test-token', code['code'], submit=True)
    written = linked[0].verifier.accounts[(user, CONSENT)]['rooms']
    assert len(written) == 16 and written[room] == now_ms + 14 * 86400 * 1000
    assert set(written) - {room} == {'!old%02d:node.test' % i for i in range(5, 20)}


def test_malformed_existing_consent_is_replaced(codes):
    manager, linked = codes; mxid, room, setup = linked[4], linked[5], linked[6]
    code = manager.create('test-token', room, 3600, 10)
    applicant(linked)
    user = mxid(setup[3].subject)
    linked[0].verifier.accounts[(user, CONSENT)] = ['planted']
    manager.apply('test-token', code['code'], submit=True)
    assert list(linked[0].verifier.accounts[(user, CONSENT)]['rooms']) == [room]


def test_consent_write_failure_creates_no_application(codes):
    manager, linked = codes; room, setup = linked[5], linked[6]
    code = manager.create('test-token', room, 3600, 10)
    applicant(linked)
    linked[0].verifier.write_account_data.side_effect = OrgError('APPLICATION_CONSENT_FAILED', 409)
    with pytest.raises(OrgError, match='APPLICATION_CONSENT_FAILED'):
        manager.apply('test-token', code['code'], submit=True)
    with setup[0].engine.connect() as conn:
        assert conn.scalar(select(func.count()).select_from(schema.workspace_join_application)) == 0
        assert conn.scalar(select(schema.workspace_invite_code.c.used)) == 0
