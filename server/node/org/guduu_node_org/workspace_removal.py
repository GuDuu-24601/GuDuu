# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Explicit administrator removal of ordinary collaboration members.

Durable scope and progress; current initiator credentials only. Never account
closure, governance offboarding, message deletion or platform impersonation.
"""
import hashlib
import json
import uuid
from urllib.parse import quote
from sqlalchemy import select, insert, update, case
from .schema import workspace_link, workspace_handover, workspace_exit, workspace_removal as removals, organization
from .workspace_handover import WorkspaceHandovers
from .workspace_delegation import revoke_workspace_grants
from .channel_archive_guard import guard_archive
from .workspace_admin_roles import WorkspaceAdminRoles
from .service import OrgError


class WorkspaceRemovals(WorkspaceHandovers):
    def _removal_actor(self, token, room):
        return WorkspaceAdminRoles(self.associations).require(token, room, 'members.remove')

    def _removal_scope(self, room):
        return (removals.c.namespace == self.service.namespace,
                removals.c.server_name == self.verifier.server_name, removals.c.room_id == room)

    def _manager(self, token, room):
        actor = self.verifier.verify(token, room)
        if not actor['manager']:
            raise OrgError('FORBIDDEN', 403)
        return actor['address']

    def _guard(self, conn, room, *, ignore_department=False, ignore_automation=False, ignore_enrollment=False):
        guard_archive(conn, self.service.namespace, self.verifier.server_name, room, ignore_department=ignore_department, ignore_automation=ignore_automation, ignore_enrollment=ignore_enrollment)
        link = conn.execute(select(workspace_link).where(*self._link_scope(room))).mappings().first()
        if not link:
            raise OrgError('WORKSPACE_ASSOCIATION_REQUIRED', 409)
        if conn.execute(select(organization.c.id).where(organization.c.namespace == self.service.namespace,
                organization.c.id == link['organization_id'])).first():
            raise OrgError('EXIT_GOVERNANCE', 409)
        active = conn.execute(select(workspace_handover).where(*self._scope(room),
                workspace_handover.c.status.in_(['pending', 'accepted', 'executing']))).mappings().all()
        if any(row['status'] != 'pending' or row['expires_at'] > int(self.service.clock()) for row in active):
            raise OrgError('HANDOVER_PENDING', 409)
        if conn.execute(select(workspace_exit.c.id).where(workspace_exit.c.namespace == self.service.namespace,
                workspace_exit.c.server_name == self.verifier.server_name, workspace_exit.c.room_id == room,
                workspace_exit.c.status == 'executing')).first():
            raise OrgError('EXIT_PENDING', 409)

    def _removal_snapshot(self, token, room, actor, target, parent):
        events = self.verifier.transport('/rooms/' + quote(room, safe='') + '/state', token)
        if not isinstance(events, list) or not all(isinstance(e, dict) and isinstance(e.get('content'), dict) for e in events):
            raise OrgError('WORKSPACE_UNAVAILABLE', 503)
        state = {(e.get('type'), e.get('state_key')): e for e in events}
        content = lambda kind, key='': state.get((kind, key), {}).get('content', {})
        creation = content('m.room.create')
        if creation.get('room_version') != '11':
            raise OrgError('HANDOVER_ROOM_VERSION', 409)
        if room != parent and (creation.get('co.guduu.organization') != parent or creation.get('type') == 'm.space'):
            raise OrgError('HANDOVER_CHANNEL_SCOPE', 409)
        if content('m.room.member', self._mxid(actor)).get('membership') != 'join':
            raise OrgError('FORBIDDEN', 403)
        power = content('m.room.power_levels'); users = power.get('users', {}); levels = power.get('events', {})
        if not isinstance(users, dict) or not isinstance(levels, dict):
            raise OrgError('WORKSPACE_UNAVAILABLE', 503)
        own = users.get(self._mxid(actor), power.get('users_default', 0))
        other = users.get(self._mxid(target), power.get('users_default', 0))
        manager = levels.get('m.room.power_levels', power.get('state_default', 50))
        kick = power.get('kick', 50)
        if any(type(value) is not int for value in (own, other, manager, kick)):
            raise OrgError('WORKSPACE_UNAVAILABLE', 503)
        if own < kick or own <= other:
            raise OrgError('FORBIDDEN', 403)
        if other >= min(50, manager):
            raise OrgError('REMOVAL_MANAGER', 409)
        member = state.get(('m.room.member', self._mxid(target)), {})
        power_id = state.get(('m.room.power_levels', ''), {}).get('event_id')
        if not isinstance(power_id, str) or not power_id or member and (not isinstance(member.get('event_id'), str) or not member['event_id']):
            raise OrgError('WORKSPACE_UNAVAILABLE', 503)
        return {'room': room, 'power': power_id, 'member': member.get('event_id', ''),
                'membership': member.get('content', {}).get('membership', ''),
                'links': self._active_links({key: value['content'] for key, value in state.items()}, parent) if room == parent else []}

    def _plan(self, token, room, actor, target):
        if not isinstance(target, str) or self.verifier.address(self._mxid(target)) != target or target == actor:
            raise OrgError('FORBIDDEN', 403)
        parent = self._removal_snapshot(token, room, actor, target, room)
        if parent['membership'] != 'join':
            raise OrgError('REMOVAL_MEMBER', 409)
        links = parent['links']
        if len(links) > 20:
            raise OrgError('HANDOVER_CHANNEL_SCOPE', 409)
        # Inspect every registered room. Lack of read access is not evidence
        # that the target is absent and cannot silently narrow removal scope.
        children = [self._removal_snapshot(token, child, actor, target, room) for child in links]
        if self._removal_snapshot(token, room, actor, target, room) != parent:
            raise OrgError('WORKSPACE_CHANGED', 409)
        selected = [row for row in children if row['membership'] in ('join', 'invite')]
        excluded = [row['room'] for row in children if row['membership'] not in ('join', 'invite')]
        return {'rooms': selected + [parent], 'links': links, 'excluded': excluded}

    def _fingerprint(self, plan):
        return hashlib.sha256(json.dumps(plan, sort_keys=True, separators=(',', ':')).encode()).hexdigest()

    def _public_removal(self, row, actor):
        return {key: row[key] for key in ('id', 'actor', 'target', 'status', 'created_at', 'completed_rooms', 'stopped_by')} | {
            'total_rooms': len(json.loads(row['plan'])['rooms']), 'can_execute': row['actor'] == actor}

    def inspect(self, token, room, target=None):
        actor = self._removal_actor(token, room)['address']
        with self.service.engine.connect() as conn:
            rows = conn.execute(select(removals).where(*self._removal_scope(room))
                                .order_by(case((removals.c.status == 'executing', 0), else_=1),
                                          removals.c.created_at.desc(), removals.c.id.desc()).limit(20)).mappings().all()
            result = {'removals': [self._public_removal(row, actor) for row in rows]}
            if target is not None:
                self._guard(conn, room)
                if any(row['status'] == 'executing' for row in rows):
                    raise OrgError('REMOVAL_PENDING', 409)
                plan = self._plan(token, room, actor, target)
                result['review'] = {'target': target, 'total_rooms': len(plan['rooms']), 'fingerprint': self._fingerprint(plan)}
            if self._removal_actor(token, room)['address'] != actor:
                raise OrgError('FORBIDDEN', 403)
            return result

    def change(self, token, room, action, *, target=None, fingerprint=None, operation=None):
        actor = self._removal_actor(token, room)['address']
        with self.service.engine.begin() as conn:
            if conn.execute(update(workspace_link).where(*self._link_scope(room)).values(prepared_at=workspace_link.c.prepared_at)).rowcount != 1:
                raise OrgError('WORKSPACE_ASSOCIATION_REQUIRED', 409)
            access = self._removal_actor(token, room)
            if access['address'] != actor:
                raise OrgError('FORBIDDEN', 403)
            if action == 'start':
                self._guard(conn, room)
                if conn.execute(select(removals.c.id).where(*self._removal_scope(room), removals.c.status == 'executing')).first():
                    raise OrgError('REMOVAL_PENDING', 409)
                plan = self._plan(token, room, actor, target)
                if not isinstance(fingerprint, str) or fingerprint != self._fingerprint(plan):
                    raise OrgError('WORKSPACE_CHANGED', 409)
                if self._removal_actor(token, room)['address'] != actor:
                    raise OrgError('FORBIDDEN', 403)
                operation = uuid.uuid4().hex
                revoke_workspace_grants(conn, self.service.namespace, self.verifier.server_name, room, [target])
                conn.execute(insert(removals).values(namespace=self.service.namespace, server_name=self.verifier.server_name,
                    room_id=room, id=operation, actor=actor, target=target, status='executing', created_at=int(self.service.clock()),
                    completed_rooms=0, plan=json.dumps(plan), stopped_by=''))
            elif action in ('step', 'stop'):
                row = conn.execute(select(removals).where(*self._removal_scope(room), removals.c.id == operation)).mappings().first()
                if row is None:
                    raise OrgError('FORBIDDEN', 403)
                if row['status'] == 'executing' and action == 'stop':
                    # Delegates may stop their own work; full managers may stop any.
                    if not access['manager'] and row['actor'] != actor:
                        raise OrgError('FORBIDDEN', 403)
                    conn.execute(update(removals).where(*self._removal_scope(room), removals.c.id == operation)
                                 .values(status='stopped', stopped_by=actor))
                elif row['status'] == 'executing':
                    if row['actor'] != actor:
                        raise OrgError('FORBIDDEN', 403)
                    self._guard(conn, room)
                    target = row['target']
                    if self.verifier.address(self._mxid(target)) != target:
                        raise OrgError('IDENTITY_UNAVAILABLE', 403)
                    plan = json.loads(row['plan']); rooms = plan['rooms']; index = row['completed_rooms']
                    parent = self._removal_snapshot(token, room, actor, target, room)
                    if parent['links'] != plan['links'] or parent['power'] != rooms[-1]['power'] or (index != len(rooms) - 1 and parent['member'] != rooms[-1]['member']):
                        raise OrgError('WORKSPACE_CHANGED', 409)
                    for previous in [r['room'] for r in rooms[:index]] + plan['excluded']:
                        if self._removal_snapshot(token, previous, actor, target, room)['membership'] in ('join', 'invite'):
                            raise OrgError('WORKSPACE_CHANGED', 409)
                    expected = rooms[index]
                    actual = parent if expected['room'] == room else self._removal_snapshot(token, expected['room'], actor, target, room)
                    if actual['power'] != expected['power']:
                        raise OrgError('WORKSPACE_CHANGED', 409)
                    if actual['membership'] in ('join', 'invite'):
                        if actual['member'] != expected['member']:
                            raise OrgError('WORKSPACE_CHANGED', 409)
                        if self._removal_actor(token, room)['address'] != actor:
                            raise OrgError('FORBIDDEN', 403)
                        self.verifier.remove_member(token, expected['room'], self._mxid(target))
                    after = self._removal_snapshot(token, expected['room'], actor, target, room)
                    if after['membership'] in ('join', 'invite') or after['power'] != expected['power']:
                        raise OrgError('WORKSPACE_CHANGED', 409)
                    if index == len(rooms) - 1:
                        if after['links'] != plan['links']:
                            raise OrgError('WORKSPACE_CHANGED', 409)
                        for previous in [r['room'] for r in rooms[:index]] + plan['excluded']:
                            if self._removal_snapshot(token, previous, actor, target, room)['membership'] in ('join', 'invite'):
                                raise OrgError('WORKSPACE_CHANGED', 409)
                    conn.execute(update(removals).where(*self._removal_scope(room), removals.c.id == operation)
                                 .values(completed_rooms=index + 1, status='completed' if index + 1 == len(rooms) else 'executing'))
            else:
                raise OrgError('INVALID_REQUEST')
            current = conn.execute(select(removals).where(*self._removal_scope(room), removals.c.id == operation)).mappings().one()
            return {'receipt': self._public_removal(current, actor)}
