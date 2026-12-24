# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Expiring application codes; every membership invitation uses its reviewer's token."""
import hashlib
import re
import secrets
import uuid
from functools import wraps
from urllib.parse import quote
from sqlalchemy import and_, case, func, insert, select, update
from sqlalchemy.exc import SQLAlchemyError
from .schema import (workspace_link, organization, workspace_handover, workspace_exit,
                     workspace_removal, workspace_invite_code as codes,
                     workspace_join_application as applications)
from .channel_archive_guard import guard_archive
from .service import OrgError
from .workspace_admin_roles import WorkspaceAdminRoles

# The applicant's own consent to be invited into exactly the organization space
# applied to. Direct-privacy modules honour it under allow_strangers:false.
INVITE_CONSENT = 'co.guduu.invite.consent.v1'
CONSENT_SECONDS = 14 * 86400
CONSENT_MAX_ENTRIES = 16


def database_errors(fn):
    @wraps(fn)
    def wrapped(*args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except SQLAlchemyError:
            raise OrgError('APPLICATION_UNAVAILABLE', 503) from None
    return wrapped


class WorkspaceInviteCodes:
    def __init__(self, associations):
        self.service, self.verifier = associations.service, associations.verifier
        self.service.engine.hide_parameters = True
        self.roles = WorkspaceAdminRoles(associations)

    def _scope(self, table, room):
        return (table.c.namespace == self.service.namespace,
                table.c.server_name == self.verifier.server_name, table.c.room_id == room)

    def _base(self, room):
        return dict(namespace=self.service.namespace, server_name=self.verifier.server_name, room_id=room)

    def _lock(self, conn, room):
        if conn.execute(update(workspace_link).where(*self._scope(workspace_link, room))
                        .values(prepared_at=workspace_link.c.prepared_at)).rowcount != 1:
            raise OrgError('WORKSPACE_ASSOCIATION_REQUIRED', 409)
        self._guard(conn, room)

    def _guard(self, conn, room):
        guard_archive(conn, self.service.namespace, self.verifier.server_name, room)
        link = conn.execute(select(workspace_link).where(*self._scope(workspace_link, room))).mappings().first()
        if not link:
            raise OrgError('WORKSPACE_ASSOCIATION_REQUIRED', 409)
        if conn.execute(select(organization.c.id).where(organization.c.namespace == self.service.namespace,
                organization.c.id == link['organization_id'])).first():
            raise OrgError('APPLICATION_SCOPE', 409)

    def _stable_management(self, conn, room):
        now = int(self.service.clock())
        if conn.execute(select(workspace_handover.c.id).where(*self._scope(workspace_handover, room),
                (workspace_handover.c.status.in_(['accepted', 'executing'])) |
                and_(workspace_handover.c.status == 'pending', workspace_handover.c.expires_at > now))).first():
            raise OrgError('HANDOVER_PENDING', 409)
        for table in (workspace_exit, workspace_removal):
            if conn.execute(select(table.c.id).where(*self._scope(table, room), table.c.status == 'executing')).first():
                raise OrgError('APPLICATION_BUSY', 409)

    def _state(self, token, room):
        events = self.verifier.transport('/rooms/' + quote(room, safe='') + '/state', token)
        if not isinstance(events, list) or not all(isinstance(e, dict) and isinstance(e.get('content'), dict) for e in events):
            raise OrgError('WORKSPACE_UNAVAILABLE', 503)
        keys = [(e.get('type'), e.get('state_key')) for e in events]
        if any(not all(isinstance(k, str) for k in pair) for pair in keys) or len(set(keys)) != len(keys):
            raise OrgError('WORKSPACE_UNAVAILABLE', 503)
        state = dict(zip(keys, events))
        creation = state.get(('m.room.create', ''), {}).get('content', {})
        if creation.get('room_version') != '11' or creation.get('type') != 'm.space' or creation.get('co.guduu.kind') != 'organization':
            raise OrgError('APPLICATION_SCOPE', 409)
        return state

    def _admin(self, token, room, delegated=False, needs_invite=False):
        actor = self.roles.require(token, room, 'applications.review') if delegated else self.verifier.verify(token, room)
        if not delegated and not actor['manager']:
            raise OrgError('FORBIDDEN', 403)
        state = self._state(token, room)
        powers = state.get(('m.room.power_levels', ''), {}).get('content', {})
        users = powers.get('users', {})
        if not isinstance(users, dict):
            raise OrgError('WORKSPACE_UNAVAILABLE', 503)
        level = users.get('@' + actor['address'] + ':' + self.verifier.server_name, powers.get('users_default', 0))
        thresholds = powers.get('events', {})
        if not isinstance(thresholds, dict):
            raise OrgError('WORKSPACE_UNAVAILABLE', 503)
        management = thresholds.get('m.room.power_levels', powers.get('state_default', 50))
        invite_threshold = powers.get('invite', 0) if needs_invite else 0
        invite = powers.get('invite', 0)
        if (type(level) is not int or type(invite) is not int or type(management) is not int
                or level < (max(invite, management, 50) if actor['manager'] else invite_threshold) or self._member(state, actor['address']) != 'join'):
            raise OrgError('FORBIDDEN', 403)
        if delegated and self.roles.require(token, room, 'applications.review') != actor:
            raise OrgError('FORBIDDEN', 403)
        return actor['address'], state

    @staticmethod
    def _code_public(row):
        return {key: row[key] for key in ('id', 'name', 'created_by', 'created_at', 'expires_at', 'capacity', 'used', 'status')}

    @staticmethod
    def _application_public(row):
        return {key: row[key] for key in ('id', 'room_id', 'code_id', 'applicant', 'status', 'created_at', 'updated_at', 'reviewed_by')}

    @database_errors
    def listing(self, token, room):
        actor, _ = self._admin(token, room, delegated=True)
        with self.service.engine.connect() as conn:
            self._guard(conn, room)
            active = and_(codes.c.status == 'active', codes.c.expires_at > int(self.service.clock()), codes.c.used < codes.c.capacity)
            links = conn.execute(select(codes).where(*self._scope(codes, room)).order_by(case((active, 0), else_=1), codes.c.created_at.desc(), codes.c.id.desc()).limit(100)).mappings().all()
            pending = applications.c.status.in_(['pending', 'inviting', 'uncertain'])
            rows = conn.execute(select(applications).where(*self._scope(applications, room)).order_by(case((pending, 0), else_=1), applications.c.created_at.desc(), applications.c.id.desc()).limit(150)).mappings().all()
            if self._admin(token, room, delegated=True)[0] != actor:
                raise OrgError('FORBIDDEN', 403)
            return {'codes': [self._code_public(row) for row in links], 'applications': [self._application_public(row) for row in rows], 'server_time': int(self.service.clock())}

    @database_errors
    def create(self, token, room, seconds, capacity):
        if type(seconds) is not int or seconds not in (3600, 86400, 604800, 2592000) or type(capacity) is not int or not 1 <= capacity <= 100:
            raise OrgError('INVALID_REQUEST')
        actor, state = self._admin(token, room)
        name = state.get(('m.room.name', ''), {}).get('content', {}).get('name')
        if not isinstance(name, str) or not name.strip() or len(name) > 80 or re.search(r'[\x00-\x1f\x7f]', name):
            raise OrgError('APPLICATION_SCOPE', 409)
        code = secrets.token_urlsafe(32)
        now = int(self.service.clock())
        values = dict(id=uuid.uuid4().hex, digest=hashlib.sha256(code.encode()).hexdigest(), name=name, created_by=actor,
                      created_at=now, expires_at=now + seconds, capacity=capacity, used=0, status='active')
        with self.service.engine.begin() as conn:
            self._lock(conn, room)
            if self._admin(token, room)[0] != actor:
                raise OrgError('FORBIDDEN', 403)
            count = conn.scalar(select(func.count()).select_from(codes).where(*self._scope(codes, room), codes.c.status == 'active', codes.c.expires_at > now, codes.c.used < codes.c.capacity))
            if count >= 20:
                raise OrgError('APPLICATION_LIMIT', 409)
            conn.execute(insert(codes).values(**self._base(room), **values))
        return {'code': code, **self._code_public(values)}

    @database_errors
    def revoke(self, token, room, code_id):
        if not isinstance(code_id, str) or not re.fullmatch(r'[0-9a-f]{32}', code_id):
            raise OrgError('INVALID_REQUEST')
        actor, _ = self._admin(token, room)
        with self.service.engine.begin() as conn:
            self._lock(conn, room)
            if self._admin(token, room)[0] != actor:
                raise OrgError('FORBIDDEN', 403)
            if conn.execute(update(codes).where(*self._scope(codes, room), codes.c.id == code_id).values(status='revoked')).rowcount != 1:
                raise OrgError('APPLICATION_NOT_FOUND', 404)
        return {'id': code_id, 'status': 'revoked'}

    def _lookup(self, conn, code):
        if not isinstance(code, str) or not re.fullmatch(r'[A-Za-z0-9_-]{43}', code):
            raise OrgError('APPLICATION_CODE_INVALID', 404)
        row = conn.execute(select(codes).where(codes.c.namespace == self.service.namespace,
            codes.c.server_name == self.verifier.server_name, codes.c.digest == hashlib.sha256(code.encode()).hexdigest())).mappings().first()
        if not row or row['status'] != 'active' or row['expires_at'] <= int(self.service.clock()):
            raise OrgError('APPLICATION_CODE_INVALID', 404)
        return row

    @database_errors
    def apply(self, token, code, submit=False):
        applicant = self.verifier.account(token)
        with self.service.engine.begin() as conn:
            link = self._lookup(conn, code)
            self._lock(conn, link['room_id'])
            link = self._lookup(conn, code)  # Recheck expiry/revocation after acquiring the shared lock.
            previous = conn.execute(select(applications).where(*self._scope(applications, link['room_id']),
                applications.c.code_id == link['id'], applications.c.applicant == applicant)).mappings().first()
            response = {'name': link['name'], 'room_id': link['room_id'], 'expires_at': link['expires_at'],
                        'available': link['used'] < link['capacity'], 'application': self._application_public(previous) if previous else None}
            if not submit or previous:
                return response
            if not response['available']:
                raise OrgError('APPLICATION_LIMIT', 409)
            joined = self.verifier.transport('/joined_rooms', token)
            if not isinstance(joined, dict) or not isinstance(joined.get('joined_rooms'), list):
                raise OrgError('WORKSPACE_UNAVAILABLE', 503)
            if link['room_id'] in joined['joined_rooms']:
                raise OrgError('APPLICATION_ALREADY_JOINED', 409)
            pending = conn.scalar(select(func.count()).select_from(applications).where(*self._scope(applications, link['room_id']), applications.c.status.in_(['pending', 'inviting', 'uncertain'])))
            if pending >= 100:
                raise OrgError('APPLICATION_LIMIT', 409)
            self._lookup(conn, code)  # Identity/membership checks may cross the expiry boundary.
            now = int(self.service.clock())
            # Written before the application exists; a failed write leaves no application.
            self._consent(token, applicant, link['room_id'], now)
            values = dict(**self._base(link['room_id']), id=uuid.uuid4().hex, code_id=link['id'], applicant=applicant,
                          status='pending', created_at=now, updated_at=now, reviewed_by='')
            conn.execute(insert(applications).values(**values))
            conn.execute(update(codes).where(*self._scope(codes, link['room_id']), codes.c.id == link['id']).values(used=codes.c.used + 1))
            response['application'] = self._application_public(values)
            response['available'] = link['used'] + 1 < link['capacity']
            return response

    def _consent(self, token, applicant, room, now):
        """Record, with the applicant's own token, consent to an invitation into this space only."""
        mxid = '@' + applicant + ':' + self.verifier.server_name
        current = self.verifier.read_account_data(token, mxid, INVITE_CONSENT)
        rooms = current.get('rooms') if isinstance(current, dict) and current.get('version') == 1 else None
        now_ms = now * 1000
        kept = {key: value for key, value in (rooms.items() if isinstance(rooms, dict) else ())
                if isinstance(key, str) and key.startswith('!') and len(key) <= 255 and key != room
                and type(value) is int and now_ms < value <= now_ms + CONSENT_SECONDS * 1000}
        # Keep the latest-expiring entries; the new consent always fits.
        kept = dict(sorted(kept.items(), key=lambda item: (-item[1], item[0]))[:CONSENT_MAX_ENTRIES - 1])
        kept[room] = now_ms + CONSENT_SECONDS * 1000
        self.verifier.write_account_data(token, mxid, INVITE_CONSENT, {'version': 1, 'rooms': kept})

    def _member(self, state, address):
        event = state.get(('m.room.member', '@' + address + ':' + self.verifier.server_name), {})
        membership = event.get('content', {}).get('membership')
        if membership not in (None, 'leave', 'knock', 'invite', 'join', 'ban'):
            raise OrgError('WORKSPACE_UNAVAILABLE', 503)
        return membership

    def _row(self, conn, room, application_id):
        row = conn.execute(select(applications).where(*self._scope(applications, room), applications.c.id == application_id)).mappings().first()
        if not row:
            raise OrgError('APPLICATION_NOT_FOUND', 404)
        return row

    def _finish(self, conn, room, row, status, actor):
        values = dict(status=status, reviewed_by=actor, updated_at=int(self.service.clock()))
        conn.execute(update(applications).where(*self._scope(applications, room), applications.c.id == row['id']).values(**values))
        return self._application_public({**row, **values})

    @database_errors
    def review(self, token, room, application_id, action):
        if action not in ('approve', 'reject', 'inspect') or not isinstance(application_id, str) or not re.fullmatch(r'[0-9a-f]{32}', application_id):
            raise OrgError('INVALID_REQUEST')
        actor, _ = self._admin(token, room, delegated=True, needs_invite=(action == 'approve'))
        with self.service.engine.begin() as conn:
            self._lock(conn, room)
            current, state = self._admin(token, room, delegated=True, needs_invite=(action == 'approve'))
            if current != actor:
                raise OrgError('FORBIDDEN', 403)
            row = self._row(conn, room, application_id)
            if row['status'] in ('invited', 'rejected'):
                return self._application_public(row)
            if action == 'reject':
                if row['status'] != 'pending':
                    raise OrgError('APPLICATION_UNCERTAIN', 409)
                return self._finish(conn, room, row, 'rejected', actor)
            target = '@' + row['applicant'] + ':' + self.verifier.server_name
            if self.verifier.address(target) != row['applicant']:
                raise OrgError('IDENTITY_UNAVAILABLE', 403)
            membership = self._member(state, row['applicant'])
            if membership in ('join', 'invite'):
                return self._finish(conn, room, row, 'invited', actor)
            if action == 'inspect' or row['status'] != 'pending':
                return self._finish(conn, room, row, 'uncertain' if row['status'] != 'pending' else 'pending', actor)
            if membership == 'ban':
                raise OrgError('APPLICATION_BANNED', 409)
            self._stable_management(conn, room)
            self._finish(conn, room, row, 'inviting', actor)
        # The intent is now durable. A crash or lost response never replays this call.
        with self.service.engine.begin() as conn:
            self._lock(conn, room)
            current, state = self._admin(token, room, delegated=True, needs_invite=(action == 'approve'))
            row = self._row(conn, room, application_id)
            if row['status'] != 'inviting' or row['reviewed_by'] != actor or current != actor:
                raise OrgError('APPLICATION_UNCERTAIN', 409)
            self._stable_management(conn, room)
            membership = self._member(state, row['applicant'])
            if membership in ('invite', 'join'):
                return self._finish(conn, room, row, 'invited', actor)
            if membership == 'ban':
                return self._finish(conn, room, row, 'uncertain', actor)
            try:
                self.verifier.invite_member(token, room, row['applicant'])
                current, state = self._admin(token, room, delegated=True, needs_invite=(action == 'approve'))
                if current != actor:
                    raise OrgError('FORBIDDEN', 403)
                status = 'invited' if self._member(state, row['applicant']) in ('invite', 'join') else 'uncertain'
            except OrgError:
                status = 'uncertain'
            return self._finish(conn, room, row, status, actor)
