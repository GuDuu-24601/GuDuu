# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Explicit archive/restore with durable uncertainty before each external write.

SQL locks serialize our own service only; Matrix has no conditional state PUT.
Restore refuses changed permissions. Uncertain writes are inspected, never replayed.
"""
import hashlib
import json
import re
import uuid
from urllib.parse import quote
from sqlalchemy import insert, select, update
from .schema import workspace_link, workspace_removal, workspace_channel_archive as archives, workspace_channel_retention
from .workspace_removal import WorkspaceRemovals
from .channel_archive_policy import archive_power
from .workspace_admin_roles import WorkspaceAdminRoles
from .service import OrgError


class WorkspaceChannelArchive(WorkspaceRemovals):
    def __init__(self, associations):
        super().__init__(associations)
        self.roles = WorkspaceAdminRoles(associations)

    def _archive_access(self, token, room, channel):
        actor = self.roles.require(token, room, 'channels.archive')
        if not actor['manager']:
            self._snapshot_archive(token, room, channel)
        return actor

    def _archive_scope(self, room, channel):
        return (archives.c.namespace == self.service.namespace, archives.c.server_name == self.verifier.server_name,
                archives.c.room_id == room, archives.c.channel == channel)

    def _lock(self, conn, room):
        if conn.execute(update(workspace_link).where(*self._link_scope(room), workspace_link.c.status == 'prepared')
                        .values(prepared_at=workspace_link.c.prepared_at)).rowcount != 1:
            raise OrgError('WORKSPACE_ASSOCIATION_REQUIRED', 409)

    def _archive_guard(self, conn, room):
        # Parent guard also blocks uncertain archives. Inspection deliberately
        # skips it so an operation can settle its own uncertainty.
        self._guard(conn, room)
        if conn.execute(select(workspace_removal.c.id).where(workspace_removal.c.namespace == self.service.namespace,
                workspace_removal.c.server_name == self.verifier.server_name, workspace_removal.c.room_id == room,
                workspace_removal.c.status == 'executing')).first():
            raise OrgError('REMOVAL_PENDING', 409)

    def _events(self, token, channel):
        value = self.verifier.transport('/rooms/' + quote(channel, safe='') + '/state', token)
        if not isinstance(value, list) or not all(isinstance(e, dict) and isinstance(e.get('content'), dict) for e in value):
            raise OrgError('WORKSPACE_UNAVAILABLE', 503)
        state = {(e.get('type'), e.get('state_key')): e for e in value}
        if len(state) != len(value):
            raise OrgError('WORKSPACE_UNAVAILABLE', 503)
        return state

    def _snapshot_archive(self, token, room, channel):
        if not isinstance(channel, str) or not re.fullmatch(r'![^\s/?#\\]{1,254}', channel) or channel == room:
            raise OrgError('ARCHIVE_SCOPE', 409)
        actor = self.roles.require(token, room, 'channels.archive')
        parent = self._events(token, room)
        if parent.get(('m.room.create', ''), {}).get('content', {}).get('room_version') != '11':
            raise OrgError('ARCHIVE_SCOPE', 409)
        link = parent.get(('m.space.child', channel), {})
        if channel not in self._active_links({key: event['content'] for key, event in parent.items()}, room):
            raise OrgError('ARCHIVE_SCOPE', 409)
        state = self._events(token, channel)
        content = lambda kind, key='': state.get((kind, key), {}).get('content', {})
        creation = content('m.room.create')
        if creation.get('room_version') != '11' or creation.get('type') == 'm.space' or creation.get('co.guduu.organization') != room:
            raise OrgError('ARCHIVE_SCOPE', 409)
        # Reject another declared active parent. Immutable owner is also required;
        # this does not claim discovery of secret links in rooms we cannot read.
        for (kind, key), event in state.items():
            if kind == 'm.space.parent' and key != room and event['content'].get('via'):
                raise OrgError('ARCHIVE_SCOPE', 409)
        member = state.get(('m.room.member', self._mxid(actor['address'])), {})
        if member.get('content', {}).get('membership') != 'join':
            raise OrgError('FORBIDDEN', 403)
        power = state.get(('m.room.power_levels', ''), {})
        after = archive_power(power.get('content'), self._mxid(actor['address']))
        ids = [link.get('event_id'), member.get('event_id'), power.get('event_id'), actor.get('membership_event'), actor.get('power_event')]
        if not all(isinstance(value, str) and value and len(value) <= 255 for value in ids):
            raise OrgError('WORKSPACE_UNAVAILABLE', 503)
        latest = self.roles.require(token, room, 'channels.archive')
        if any(latest.get(key) != actor.get(key) for key in ('address', 'manager', 'membership_event', 'power_event')):
            raise OrgError('WORKSPACE_CHANGED', 409)
        return {'actor': actor['address'], 'channel': channel, 'ids': ids, 'before': power['content'], 'after': after}

    def _digest(self, plan):
        return hashlib.sha256(json.dumps(plan, sort_keys=True, separators=(',', ':')).encode()).hexdigest()

    def _row(self, conn, room, channel):
        return conn.execute(select(archives).where(*self._archive_scope(room, channel))).mappings().first()

    def _public_archive(self, row):
        return {key: row[key] for key in ('id', 'channel', 'status', 'created_at')} if row else None

    def preview(self, token, room, channel):
        plan = self._snapshot_archive(token, room, channel)
        with self.service.engine.connect() as conn:
            self._archive_guard(conn, room)
            row = self._row(conn, room, channel)
            if row and row['status'] not in ('restored', 'cancelled'):
                raise OrgError('ARCHIVE_EXISTS', 409)
        if plan['before'] == plan['after']:
            raise OrgError('ARCHIVE_ALREADY_READONLY', 409)
        return {'fingerprint': self._digest(plan), 'channel': channel}

    def read(self, token, room, channel):
        self._archive_access(token, room, channel)
        with self.service.engine.connect() as conn:
            if not conn.execute(select(workspace_link.c.room_id).where(*self._link_scope(room))).first():
                raise OrgError('WORKSPACE_ASSOCIATION_REQUIRED', 409)
            row = self._row(conn, room, channel)
        self._archive_access(token, room, channel)
        return {'record': self._public_archive(row)}

    def archive(self, token, room, channel, fingerprint):
        if not isinstance(fingerprint, str) or not re.fullmatch('[a-f0-9]{64}', fingerprint):
            raise OrgError('INVALID_REQUEST')
        with self.service.engine.begin() as conn:
            self._lock(conn, room)
            self._archive_guard(conn, room)
            previous = self._row(conn, room, channel)
            if previous and previous['status'] not in ('restored', 'cancelled'):
                raise OrgError('ARCHIVE_EXISTS', 409)
            plan = self._snapshot_archive(token, room, channel)
            if self._digest(plan) != fingerprint or plan['before'] == plan['after']:
                raise OrgError('ARCHIVE_CONFLICT', 409)
            row = dict(id=uuid.uuid4().hex, actor=plan['actor'], status='archive_uncertain', created_at=int(self.service.clock()),
                       plan=json.dumps(plan, sort_keys=True), archive_event='')
            if previous:
                conn.execute(update(archives).where(*self._archive_scope(room, channel)).values(**row))
            else:
                conn.execute(insert(archives).values(namespace=self.service.namespace, server_name=self.verifier.server_name,
                    room_id=room, channel=channel, **row))
        return self._write(token, room, channel, row['id'], plan, restore=False)

    def _restore_plan(self, conn, token, room, channel, entry=None):
        self._archive_guard(conn, room)
        retention = conn.execute(select(workspace_channel_retention.c.status).where(
            workspace_channel_retention.c.namespace == self.service.namespace,
            workspace_channel_retention.c.server_name == self.verifier.server_name,
            workspace_channel_retention.c.room_id == room,
            workspace_channel_retention.c.channel == channel)).scalar_one_or_none()
        if retention is not None and retention != 'restored':
            raise OrgError('CHANNEL_RECOVERY_EXISTS', 409)
        row = self._row(conn, room, channel)
        if not row or entry is not None and row['id'] != entry or row['status'] != 'archived':
            raise OrgError('ARCHIVE_CONFLICT', 409)
        current = self._snapshot_archive(token, room, channel)
        saved = json.loads(row['plan'])
        if current['ids'][2] != row['archive_event'] or current['before'] != saved['after']:
            raise OrgError('ARCHIVE_CONFLICT', 409)
        current['after'] = saved['before']
        return row, current

    def preview_restore(self, token, room, channel):
        # Read-only eligibility check; restore repeats this under the organization lock.
        self._archive_access(token, room, channel)
        with self.service.engine.connect() as conn:
            row, _ = self._restore_plan(conn, token, room, channel)
            self._archive_access(token, room, channel)
            return {'record': self._public_archive(row)}

    def restore(self, token, room, channel, entry):
        with self.service.engine.begin() as conn:
            self._lock(conn, room)
            row, current = self._restore_plan(conn, token, room, channel, entry)
            conn.execute(update(archives).where(*self._archive_scope(room, channel)).values(status='restore_uncertain'))
        return self._write(token, room, channel, entry, current, restore=True)

    def _write(self, token, room, channel, entry, expected, *, restore):
        status = 'restore_uncertain' if restore else 'archive_uncertain'
        with self.service.engine.begin() as conn:
            self._lock(conn, room)
            row = self._row(conn, room, channel)
            if not row or row['id'] != entry or row['status'] != status:
                raise OrgError('ARCHIVE_CONFLICT', 409)
            # Known pre-write rejection may safely unlock; no request was sent.
            try:
                current = self._snapshot_archive(token, room, channel)
                if restore:
                    current['after'] = expected['after']
                if current != expected:
                    raise OrgError('ARCHIVE_CONFLICT', 409)
            except OrgError:
                conn.execute(update(archives).where(*self._archive_scope(room, channel))
                             .values(status='archived' if restore else 'cancelled'))
                return {'record': self._public_archive(dict(row, status='archived' if restore else 'cancelled')), 'conflict': True}
            try:
                self.verifier.put_state(token, channel, 'm.room.power_levels', expected['after'])
            except Exception:
                # Do not expose raw upstream errors or retry writes with uncertain effects.
                return {'record': self._public_archive(row)}
        return self.inspect(token, room, channel, entry)

    def inspect(self, token, room, channel, entry):
        self._archive_access(token, room, channel)
        with self.service.engine.begin() as conn:
            self._lock(conn, room)
            row = self._row(conn, room, channel)
            if not row or row['id'] != entry:
                raise OrgError('ARCHIVE_CONFLICT', 409)
            if row['status'] in ('archive_uncertain', 'restore_uncertain'):
                current = self._snapshot_archive(token, room, channel)
                saved = json.loads(row['plan'])
                restoring = row['status'] == 'restore_uncertain'
                wanted = saved['before'] if restoring else saved['after']
                old_event = row['archive_event'] if restoring else saved['ids'][2]
                if current['before'] == wanted and current['ids'][2] != old_event:
                    changes = {'status': 'restored' if restoring else 'archived'}
                    if not restoring:
                        changes['archive_event'] = current['ids'][2]
                    conn.execute(update(archives).where(*self._archive_scope(room, channel)).values(**changes))
                    row = dict(row, **changes)
            self._archive_access(token, room, channel)
            return {'record': self._public_archive(row)}
