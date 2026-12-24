# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Bounded channel invitations; approval and explicitly granted robot execution.

No user token is retained. A durable use is reserved before one external invite;
unknown effects are only observed. Workspace membership is never granted here.
"""
import hashlib
import json
import re
import secrets
import uuid
from sqlalchemy import insert, select, update, func, case
from .schema import (channel_invite_link as links, channel_invite_use as uses,
                     channel_invite_policy as policies, workspace_channel_archive as archives,
                     workspace_channel_retention as retention)
from .workspace_invite_codes import WorkspaceInviteCodes, database_errors
from .workspace_channel_archive import WorkspaceChannelArchive
from .service import OrgError


class ChannelInviteLinks(WorkspaceInviteCodes):
    def __init__(self, associations, host=None):
        super().__init__(associations)
        self.archive = WorkspaceChannelArchive(associations)
        # Separately injected for this feature; no implicit department delegation.
        self.host = host

    def _where(self, table, room, channel):
        return (*self._scope(table, room), table.c.channel == channel)

    def _guard_channel(self, conn, room, channel):
        self._lock(conn, room)
        self._stable_management(conn, room)
        for table in (archives, retention):
            status = conn.execute(select(table.c.status).where(*self._where(table, room, channel))).scalar_one_or_none()
            if status is not None and status not in ('restored', 'cancelled'):
                raise OrgError('CHANNEL_INVITE_UNAVAILABLE', 409)

    def _snapshot(self, token, room, channel):
        actor, _ = self._admin(token, room)
        snap = self.archive._snapshot_archive(token, room, channel)
        powers = snap['before']
        own = powers.get('users', {}).get('@' + actor + ':' + self.verifier.server_name, powers.get('users_default', 0))
        required = powers.get('invite', 0)
        if type(required) is not int or own < required or snap['actor'] != actor:
            raise OrgError('FORBIDDEN', 403)
        return {'actor': actor, 'ids': snap['ids']}

    def _robot_authority(self, room, channel, grantor):
        if self.host is None:
            raise OrgError('CHANNEL_INVITE_DIRECT_UNAVAILABLE', 409)
        authority = self.host.inspect(room, channel, grantor)
        credential = self.host.credentials(room)
        if credential.address != authority['identity']:
            raise OrgError('CHANNEL_INVITE_DIRECT_UNAVAILABLE', 409)
        # Observe the grantor using the verified independent service session.
        observed = self.verifier._observe_member(credential.token, room, grantor)
        child = self.archive._events(credential.token, channel)
        human = '@' + grantor + ':' + self.verifier.server_name
        member = child.get(('m.room.member', human), {})
        power = child.get(('m.room.power_levels', ''), {})
        levels = power.get('content', {})
        thresholds = levels.get('events', {})
        own = levels.get('users', {}).get(human, levels.get('users_default', 0))
        required = max(50, levels.get('invite', 0), thresholds.get('m.room.power_levels', levels.get('state_default', 50)))
        if not observed['manager'] or member.get('content', {}).get('membership') != 'join' or own < required:
            raise OrgError('FORBIDDEN', 403)
        parent = self.archive._events(credential.token, room)
        ids = [parent.get(('m.space.child', channel), {}).get('event_id'), member.get('event_id'), power.get('event_id'), observed['membership_event'], observed['power_event']]
        if not all(isinstance(value, str) and value for value in ids):
            raise OrgError('CHANNEL_INVITE_DIRECT_UNAVAILABLE', 409)
        return {'actor': grantor, 'ids': ids, 'robot': credential.address}, credential

    @staticmethod
    def _public(row):
        return {key: row[key] for key in ('id', 'name', 'created_by', 'created_at', 'expires_at', 'capacity', 'used', 'mode', 'status')}

    @staticmethod
    def _use(row):
        return {key: row[key] for key in ('id', 'link_id', 'applicant', 'status', 'created_at')}

    def _paused(self, conn, room, channel):
        return bool(conn.execute(select(policies.c.paused).where(*self._where(policies, room, channel))).scalar_one_or_none())

    @database_errors
    def listing(self, token, room, channel):
        before = self._snapshot(token, room, channel)
        direct = False
        if self.host is not None:
            try:
                authority, _ = self._robot_authority(room, channel, before['actor'])
                direct = authority['ids'] == before['ids']
            except (OrgError, ValueError, TypeError):
                pass
        with self.service.engine.begin() as conn:
            self._guard_channel(conn, room, channel)
            rows = conn.execute(select(links).where(*self._where(links, room, channel)).order_by(case(((links.c.status == 'active') & (links.c.expires_at > int(self.service.clock())) & (links.c.used < links.c.capacity), 0), else_=1), links.c.created_at.desc(), links.c.id.desc()).limit(100)).mappings().all()
            requests = conn.execute(select(uses).where(*self._where(uses, room, channel), uses.c.status.in_(['pending', 'uncertain'])).order_by(uses.c.created_at).limit(100)).mappings().all()
            if self._snapshot(token, room, channel) != before:
                raise OrgError('WORKSPACE_CHANGED', 409)
            return dict(links=[self._public(row) for row in rows], requests=[self._use(row) for row in requests],
                        paused=self._paused(conn, room, channel), direct_available=direct, server_time=int(self.service.clock()))

    @database_errors
    def create(self, token, room, channel, seconds, capacity, mode, request_id):
        if (type(seconds) is not int or seconds not in (3600, 86400, 604800, 2592000) or
                type(capacity) is not int or not 1 <= capacity <= 100 or mode not in ('approval', 'direct') or
                not isinstance(request_id, str) or not re.fullmatch('[a-f0-9]{32}', request_id)):
            raise OrgError('INVALID_REQUEST')
        before = self._snapshot(token, room, channel)
        authority = before
        if mode == 'direct':
            authority, _ = self._robot_authority(room, channel, before['actor'])
            if authority['ids'] != before['ids']:
                raise OrgError('WORKSPACE_CHANGED', 409)
        state = self.archive._events(token, channel)
        name = state.get(('m.room.name', ''), {}).get('content', {}).get('name')
        if not isinstance(name, str) or not 1 <= len(name.strip()) <= 80:
            raise OrgError('CHANNEL_INVITE_UNAVAILABLE', 409)
        code = secrets.token_urlsafe(32)
        now = int(self.service.clock())
        values = dict(id=request_id, digest=hashlib.sha256(code.encode()).hexdigest(), name=name,
                      created_by=before['actor'], created_at=now, expires_at=now + seconds,
                      capacity=capacity, used=0, mode=mode, status='active', authority=json.dumps(authority, sort_keys=True))
        with self.service.engine.begin() as conn:
            self._guard_channel(conn, room, channel)
            previous = conn.execute(select(links).where(*self._where(links, room, channel), links.c.id == request_id)).mappings().first()
            if previous:
                if any(previous[key] != values[key] for key in ('created_by', 'capacity', 'mode')) or previous['expires_at'] - previous['created_at'] != seconds:
                    raise OrgError('CHANNEL_INVITE_CONFLICT', 409)
                return {'link': self._public(previous), 'code': None}
            if self._paused(conn, room, channel):
                raise OrgError('CHANNEL_INVITE_PAUSED', 409)
            count = conn.scalar(select(func.count()).select_from(links).where(*self._where(links, room, channel), links.c.status == 'active', links.c.expires_at > now))
            if count >= 20:
                raise OrgError('CHANNEL_INVITE_LIMIT', 409)
            if self._snapshot(token, room, channel) != before:
                raise OrgError('WORKSPACE_CHANGED', 409)
            if mode == 'direct' and self._robot_authority(room, channel, before['actor'])[0] != authority:
                raise OrgError('WORKSPACE_CHANGED', 409)
            conn.execute(insert(links).values(**self._base(room), channel=channel, **values))
        return {'link': self._public(values), 'code': code}

    @database_errors
    def change(self, token, room, channel, action, identity=None):
        before = self._snapshot(token, room, channel)
        if action not in ('pause', 'resume', 'revoke') or action == 'revoke' and (not isinstance(identity, str) or not re.fullmatch('[a-f0-9]{32}', identity)):
            raise OrgError('INVALID_REQUEST')
        with self.service.engine.begin() as conn:
            self._guard_channel(conn, room, channel)
            if self._snapshot(token, room, channel) != before:
                raise OrgError('WORKSPACE_CHANGED', 409)
            if action == 'revoke':
                if conn.execute(update(links).where(*self._where(links, room, channel), links.c.id == identity).values(status='revoked')).rowcount != 1:
                    raise OrgError('CHANNEL_INVITE_NOT_FOUND', 404)
            else:
                exists = conn.execute(select(policies).where(*self._where(policies, room, channel))).first()
                if exists:
                    conn.execute(update(policies).where(*self._where(policies, room, channel)).values(paused=action == 'pause'))
                else:
                    conn.execute(insert(policies).values(**self._base(room), channel=channel, paused=action == 'pause'))
        return {'completed': True}

    def _lookup(self, conn, code):
        if not isinstance(code, str) or not re.fullmatch('[A-Za-z0-9_-]{43}', code):
            raise OrgError('CHANNEL_INVITE_INVALID', 404)
        row = conn.execute(select(links).where(links.c.namespace == self.service.namespace,
            links.c.server_name == self.verifier.server_name, links.c.digest == hashlib.sha256(code.encode()).hexdigest())).mappings().first()
        if not row:
            raise OrgError('CHANNEL_INVITE_INVALID', 404)
        return row

    def _active(self, conn, row):
        if row['status'] != 'active' or row['expires_at'] <= int(self.service.clock()) or self._paused(conn, row['room_id'], row['channel']):
            raise OrgError('CHANNEL_INVITE_INVALID', 409)

    @database_errors
    def redeem(self, token, code, submit=False):
        actor = self.verifier.account(token)
        run = None
        with self.service.engine.begin() as conn:
            link = self._lookup(conn, code)
            room, channel = link['room_id'], link['channel']
            self._guard_channel(conn, room, channel)
            link = self._lookup(conn, code)
            member = self.verifier.verify(token, room)
            if member['address'] != actor or not isinstance(member.get('membership_event'), str):
                raise OrgError('FORBIDDEN', 403)
            previous = conn.execute(select(uses).where(*self._where(uses, room, channel), uses.c.link_id == link['id'], uses.c.applicant == actor)).mappings().first()
            if previous and previous['membership_event'] != member['membership_event']:
                raise OrgError('FORBIDDEN', 403)
            self._active(conn, link)
            response = dict(name=link['name'], room_id=room, channel=channel, mode=link['mode'], expires_at=link['expires_at'],
                            available=link['used'] < link['capacity'], request=self._use(previous) if previous else None)
            if not submit or previous:
                return response
            if not response['available']:
                raise OrgError('CHANNEL_INVITE_LIMIT', 409)
            if link['mode'] == 'direct' and self._robot_authority(room, channel, link['created_by'])[0] != json.loads(link['authority']):
                raise OrgError('CHANNEL_INVITE_AUTHORITY_CHANGED', 409)
            latest = self.verifier.verify(token, room)
            if (latest['address'], latest['membership_event']) != (actor, member['membership_event']):
                raise OrgError('FORBIDDEN', 403)
            self._active(conn, link)
            pending = conn.scalar(select(func.count()).select_from(uses).where(*self._where(uses, room, channel), uses.c.status.in_(['pending', 'uncertain'])))
            if pending >= 100:
                raise OrgError('CHANNEL_INVITE_LIMIT', 409)
            values = dict(**self._base(room), channel=channel, id=uuid.uuid4().hex, link_id=link['id'], applicant=actor,
                          membership_event=member['membership_event'], status='uncertain' if link['mode'] == 'direct' else 'pending',
                          created_at=int(self.service.clock()), updated_at=int(self.service.clock()))
            conn.execute(insert(uses).values(**values))
            conn.execute(update(links).where(*self._where(links, room, channel), links.c.id == link['id']).values(used=links.c.used + 1))
            response.update(request=self._use(values), available=link['used'] + 1 < link['capacity'])
            if link['mode'] == 'direct':
                run = values['id']
        if run:
            response['request'] = self._deliver(token, room, channel, run, direct=True, execute=True)
        return response

    @database_errors
    def review(self, token, room, channel, identity, action):
        if action not in ('approve', 'reject', 'inspect') or not isinstance(identity, str) or not re.fullmatch('[a-f0-9]{32}', identity):
            raise OrgError('INVALID_REQUEST')
        self._snapshot(token, room, channel)
        execute = False
        with self.service.engine.begin() as conn:
            self._guard_channel(conn, room, channel)
            self._snapshot(token, room, channel)
            row = conn.execute(select(uses).where(*self._where(uses, room, channel), uses.c.id == identity)).mappings().first()
            if not row:
                raise OrgError('CHANNEL_INVITE_NOT_FOUND', 404)
            if row['status'] in ('invited', 'rejected'):
                return self._use(row)
            if action == 'reject' and row['status'] == 'pending':
                conn.execute(update(uses).where(*self._where(uses, room, channel), uses.c.id == identity).values(status='rejected', updated_at=int(self.service.clock())))
                return self._use({**row, 'status': 'rejected'})
            if action == 'approve' and row['status'] == 'pending':
                conn.execute(update(uses).where(*self._where(uses, room, channel), uses.c.id == identity).values(status='uncertain'))
                execute = True
        return self._deliver(token, room, channel, identity, direct=False, execute=execute)

    def _deliver(self, token, room, channel, identity, *, direct, execute):
        with self.service.engine.begin() as conn:
            self._guard_channel(conn, room, channel)
            row = conn.execute(select(uses).where(*self._where(uses, room, channel), uses.c.id == identity)).mappings().one()
            if row['status'] != 'uncertain':
                return self._use(row)
            link = conn.execute(select(links).where(*self._where(links, room, channel), links.c.id == row['link_id'])).mappings().one()
            effect_token = token
            if direct:
                actor = self.verifier.verify(token, room)
                if (actor['address'], actor['membership_event']) != (row['applicant'], row['membership_event']):
                    raise OrgError('FORBIDDEN', 403)
                authority, credential = self._robot_authority(room, channel, link['created_by'])
                if authority != json.loads(link['authority']):
                    raise OrgError('CHANNEL_INVITE_AUTHORITY_CHANGED', 409)
                effect_token = credential.token
            else:
                self._snapshot(token, room, channel)
            parent = self.archive._events(effect_token, room)
            target = '@' + row['applicant'] + ':' + self.verifier.server_name
            member = parent.get(('m.room.member', target), {})
            if member.get('content', {}).get('membership') != 'join' or member.get('event_id') != row['membership_event']:
                raise OrgError('FORBIDDEN', 403)
            state = self.archive._events(effect_token, channel)
            membership = self._member(state, row['applicant'])
            if membership not in ('join', 'invite') and execute:
                self._active(conn, link)
                if membership == 'ban':
                    raise OrgError('FORBIDDEN', 403)
                try:
                    self.verifier.invite_member(effect_token, channel, row['applicant'])
                except OrgError:
                    return self._use(row)
                state = self.archive._events(effect_token, channel)
                membership = self._member(state, row['applicant'])
            if membership in ('join', 'invite'):
                conn.execute(update(uses).where(*self._where(uses, room, channel), uses.c.id == identity).values(status='invited', updated_at=int(self.service.clock())))
                return self._use({**row, 'status': 'invited'})
            return self._use(row)
