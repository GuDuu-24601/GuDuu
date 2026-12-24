# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Consent-based Matrix handover with durable, one-room-at-a-time recovery.

Only the initiating user's request-scoped token executes writes. No credentials
are persisted and no service account or platform administrator is granted power.
"""
import copy
import json
import re
import uuid
from urllib.parse import quote
from sqlalchemy import select, insert, update, or_, and_
from .schema import workspace_link, workspace_handover, workspace_exit, workspace_removal, workspace_channel_retention
from .channel_archive_guard import guard_archive
from .service import OrgError
from .workspace_delegation import revoke_workspace_grants


class WorkspaceHandovers:
    def __init__(self, associations):
        self.associations = associations
        self.service = associations.service
        self.verifier = associations.verifier

    def _state(self, token, room):
        events = self.verifier.transport('/rooms/' + quote(room, safe='') + '/state', token)
        if not isinstance(events, list) or not all(isinstance(e, dict) and isinstance(e.get('content'), dict) for e in events):
            raise OrgError('WORKSPACE_UNAVAILABLE', 503)
        return {(e.get('type'), e.get('state_key')): e['content'] for e in events}

    def _mxid(self, address):
        return '@' + address + ':' + self.verifier.server_name

    def _links(self, state):
        links = []
        for (kind, key), content in state.items():
            if kind != 'm.space.child':
                continue
            via = content.get('via')
            # Removed links may retain order/suggested metadata. They are not
            # registered channels and must never enter a transfer/exit plan.
            if 'via' not in content or via == []:
                continue
            if (not isinstance(via, list)
                    or any(not isinstance(server, str) or not server or len(server) > 255 for server in via)
                    or not isinstance(key, str)
                    or not re.fullmatch(r'![^\s/?#\\]{1,254}', key)):
                raise OrgError('WORKSPACE_UNAVAILABLE', 503)
            links.append(key)
        return sorted(links)

    def _active_links(self, state, room):
        """Ignore only server-verified history cleanup in this exact organization.

        A hidden directory item, missing channel state or pending cleanup is never
        proof of deletion. Keep the raw association for historical evidence.
        """
        links = self._links(state)
        table = workspace_channel_retention
        with self.service.engine.connect() as conn:
            rows = conn.execute(select(table.c.channel, table.c.status).where(
                table.c.namespace == self.service.namespace,
                table.c.server_name == self.verifier.server_name,
                table.c.room_id == room,
                table.c.status.in_(['purge_uncertain', 'purged']))).all()
        if any(row.status == 'purge_uncertain' for row in rows):
            raise OrgError('CHANNEL_CLEANUP_PENDING', 409)
        removed = {row.channel for row in rows if row.status == 'purged'}
        return [channel for channel in links if channel not in removed]

    def _plan_room(self, token, room, source, target, organization):
        state = self._state(token, room)
        creation = state.get(('m.room.create', ''), {})
        # Room v12 creator privileges are not transferable using power levels.
        if creation.get('room_version') != '11':
            raise OrgError('HANDOVER_ROOM_VERSION', 409)
        if room != organization and (creation.get('co.guduu.organization') != organization or creation.get('type') == 'm.space'):
            raise OrgError('HANDOVER_CHANNEL_SCOPE', 409)
        for person in (source, target):
            if state.get(('m.room.member', person), {}).get('membership') != 'join':
                raise OrgError('HANDOVER_CHANNEL_MEMBERSHIP', 409)
        power = state.get(('m.room.power_levels', ''), {})
        users = power.get('users', {})
        thresholds = power.get('events', {})
        if not isinstance(users, dict) or not isinstance(thresholds, dict):
            raise OrgError('HANDOVER_PERMISSION', 409)
        level = users.get(source, power.get('users_default', 0))
        required = thresholds.get('m.room.power_levels', power.get('state_default', 50))
        numbers = [level, required, power.get('users_default', 0), *users.values()]
        if any(type(n) is not int for n in numbers) or level < 100 or level < required:
            raise OrgError('HANDOVER_PERMISSION', 409)
        if any(user != source and value >= level for user, value in users.items()):
            raise OrgError('HANDOVER_PERMISSION', 409)
        after = copy.deepcopy(power)
        after.setdefault('users', {})[target] = level
        after['users'][source] = 0
        return {'room': room, 'before': power, 'after': after}

    def _scope(self, room):
        return (workspace_handover.c.namespace == self.service.namespace,
                workspace_handover.c.server_name == self.verifier.server_name,
                workspace_handover.c.room_id == room)

    def _link_scope(self, room):
        return (workspace_link.c.namespace == self.service.namespace,
                workspace_link.c.server_name == self.verifier.server_name,
                workspace_link.c.room_id == room)

    def _public(self, row, actor):
        status = row['status']
        if status == 'pending' and row['expires_at'] <= int(self.service.clock()):
            status = 'expired'
        return {'id': row['id'], 'status': status, 'sender': row['sender'], 'recipient': row['recipient'],
                'is_sender': row['sender'] == actor, 'is_recipient': row['recipient'] == actor,
                'completed_rooms': row['completed_rooms'], 'total_rooms': len(json.loads(row['plan'])),
                'expires_at': row['expires_at']}

    def pending(self, token):
        # Account-bound receipts only. Listing never executes a transfer or reads
        # organization contents using an administrator's credentials.
        address = self.verifier.account(token)
        now = int(self.service.clock())
        with self.service.engine.connect() as conn:
            rows = conn.execute(select(workspace_handover).where(
                workspace_handover.c.namespace == self.service.namespace,
                workspace_handover.c.server_name == self.verifier.server_name,
                or_(workspace_handover.c.sender == address, workspace_handover.c.recipient == address),
                or_(workspace_handover.c.status.in_(['accepted', 'executing']),
                    and_(workspace_handover.c.status == 'pending', workspace_handover.c.expires_at > now))
            ).order_by(workspace_handover.c.created_at.desc(), workspace_handover.c.id.desc())).mappings().all()
        return {'handovers': [{'room_id': row['room_id'], 'receipt': self._public(row, address)} for row in rows]}

    def inspect(self, token, room):
        actor = self.verifier.verify(token, room)
        state = self._state(token, room)
        candidates = []
        if actor['manager']:
            for (kind, key), content in state.items():
                if kind == 'm.room.member' and content.get('membership') == 'join':
                    address = self.verifier.address(key)
                    if address and address != actor['address']:
                        candidates.append({'id': address, 'name': content.get('displayname') or address})
        with self.service.engine.connect() as conn:
            linked = conn.execute(select(workspace_link).where(*self._link_scope(room))).first() is not None
            rows = conn.execute(select(workspace_handover).where(*self._scope(room)).order_by(workspace_handover.c.created_at.desc(), workspace_handover.c.id.desc())).mappings().all()
        # Receipts are visible only to the participants, not arbitrary members.
        visible = [self._public(r, actor['address']) for r in rows if actor['address'] in (r['sender'], r['recipient'])]
        return {'linked': linked, 'can_offer': actor['manager'] and linked, 'candidates': candidates,
                'handovers': visible[:20]}

    def change(self, token, room, action, *, target=None, operation=None):
        actor = self.verifier.verify(token, room)
        address = actor['address']
        now = int(self.service.clock())
        with self.service.engine.begin() as conn:
            # Serialize offer/accept/cancel/steps per organization across workers.
            if conn.execute(update(workspace_link).where(*self._link_scope(room)).values(prepared_at=workspace_link.c.prepared_at)).rowcount != 1:
                raise OrgError('WORKSPACE_ASSOCIATION_REQUIRED', 409)
            if action in ('offer', 'accept', 'step'):
                guard_archive(conn, self.service.namespace, self.verifier.server_name, room)
            if action == 'offer':
                if conn.execute(select(workspace_removal.c.id).where(
                        workspace_removal.c.namespace == self.service.namespace, workspace_removal.c.server_name == self.verifier.server_name,
                        workspace_removal.c.room_id == room, workspace_removal.c.status == 'executing')).first():
                    raise OrgError('REMOVAL_PENDING', 409)
                if conn.execute(select(workspace_exit.c.subject).where(
                        workspace_exit.c.namespace == self.service.namespace, workspace_exit.c.server_name == self.verifier.server_name,
                        workspace_exit.c.room_id == room, workspace_exit.c.status == 'executing')).first():
                    raise OrgError('EXIT_PENDING', 409)
                if not actor['manager'] or self.verifier.address(self._mxid(target or '')) != target or target == address:
                    raise OrgError('FORBIDDEN', 403)
                existing = conn.execute(select(workspace_handover).where(*self._scope(room), workspace_handover.c.status.in_(['pending', 'accepted', 'executing']))).mappings().all()
                if any(r['status'] != 'pending' or r['expires_at'] > now for r in existing):
                    raise OrgError('HANDOVER_PENDING', 409)
                state = self._state(token, room)
                channels = self._active_links(state, room)
                if len(channels) > 20 or any(not isinstance(c, str) or not c.startswith('!') for c in channels):
                    raise OrgError('HANDOVER_CHANNEL_SCOPE', 409)
                source, recipient = self._mxid(address), self._mxid(target)
                plan = [self._plan_room(token, c, source, recipient, room) for c in channels + [room]]
                if self.verifier.verify(token, room)['fingerprint'] != actor['fingerprint']:
                    raise OrgError('WORKSPACE_CHANGED', 409)
                conn.execute(insert(workspace_handover).values(namespace=self.service.namespace, server_name=self.verifier.server_name,
                    room_id=room, id=uuid.uuid4().hex, sender=address, recipient=target, status='pending',
                    created_at=now, expires_at=now + 7 * 86400, completed_rooms=0, plan=json.dumps(plan),
                    organization_fingerprint=actor['fingerprint']))
            else:
                row = conn.execute(select(workspace_handover).where(*self._scope(room), workspace_handover.c.id == operation)).mappings().first()
                if not row or address not in (row['sender'], row['recipient']):
                    raise OrgError('FORBIDDEN', 403)
                status = row['status']
                if any(self.verifier.address(self._mxid(person)) != person for person in (row['sender'], row['recipient'])):
                    raise OrgError('IDENTITY_UNAVAILABLE', 403)
                if status == 'completed' and action == 'step' and address == row['sender']:
                    return self.inspect(token, room)
                if action in ('accept', 'decline', 'cancel'):
                    expected = row['sender'] if action == 'cancel' else row['recipient']
                    if address != expected or status != 'pending' or row['expires_at'] <= now:
                        raise OrgError('HANDOVER_UNAVAILABLE', 409)
                    if actor['fingerprint'] != row['organization_fingerprint']:
                        raise OrgError('WORKSPACE_CHANGED', 409)
                    next_status = {'accept': 'accepted', 'decline': 'declined', 'cancel': 'cancelled'}[action]
                    if action == 'accept':
                        revoke_workspace_grants(conn, self.service.namespace, self.verifier.server_name,
                                                room, [row['sender'], row['recipient']])
                    conn.execute(update(workspace_handover).where(*self._scope(room), workspace_handover.c.id == operation).values(status=next_status))
                elif action == 'step':
                    if address != row['sender'] or status not in ('accepted', 'executing'):
                        raise OrgError('FORBIDDEN', 403)
                    plan = json.loads(row['plan'])
                    source, recipient = self._mxid(row['sender']), self._mxid(row['recipient'])
                    state = self._state(token, room)
                    if self._active_links(state, room) != sorted(p['room'] for p in plan[:-1]):
                        raise OrgError('WORKSPACE_CHANGED', 409)
                    for person in (source, recipient):
                        if state.get(('m.room.member', person), {}).get('membership') != 'join':
                            raise OrgError('HANDOVER_UNAVAILABLE', 409)
                    index = row['completed_rooms']
                    if index >= len(plan):
                        raise OrgError('HANDOVER_UNAVAILABLE', 409)
                    entry = plan[index]
                    current = self._state(token, entry['room'])
                    for person in (source, recipient):
                        if current.get(('m.room.member', person), {}).get('membership') != 'join':
                            raise OrgError('HANDOVER_CHANNEL_MEMBERSHIP', 409)
                    power = current.get(('m.room.power_levels', ''), {})
                    if power not in (entry['before'], entry['after']):
                        raise OrgError('WORKSPACE_CHANGED', 409)
                    # Recheck earlier receipts before the final organization write.
                    if index == len(plan) - 1:
                        for previous in plan[:-1]:
                            previous_state = self._state(token, previous['room'])
                            if any(previous_state.get(('m.room.member', person), {}).get('membership') != 'join' for person in (source, recipient)):
                                raise OrgError('HANDOVER_CHANNEL_MEMBERSHIP', 409)
                            if previous_state.get(('m.room.power_levels', ''), {}) != previous['after']:
                                raise OrgError('WORKSPACE_CHANGED', 409)
                    if power != entry['after']:
                        self.verifier.put_state(token, entry['room'], 'm.room.power_levels', entry['after'])
                    if self._state(token, entry['room']).get(('m.room.power_levels', ''), {}) != entry['after']:
                        raise OrgError('WORKSPACE_CHANGED', 409)
                    if index == len(plan) - 1 and self._active_links(self._state(token, room), room) != sorted(p['room'] for p in plan[:-1]):
                        raise OrgError('WORKSPACE_CHANGED', 409)
                    conn.execute(update(workspace_handover).where(*self._scope(room), workspace_handover.c.id == operation).values(
                        completed_rooms=index + 1, status='completed' if index + 1 == len(plan) else 'executing'))
                else:
                    raise OrgError('INVALID_REQUEST')
        return self.inspect(token, room)
