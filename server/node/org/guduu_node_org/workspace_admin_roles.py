# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Revocable node-service roles. Never grant upstream room powers or store tokens."""
import json
import re
import uuid
from urllib.parse import quote
from sqlalchemy import insert, select, update
from .schema import workspace_link, workspace_admin_role as roles
from .service import OrgError

PERMISSIONS = ('members.remove', 'channels.archive', 'applications.review', 'audit.read', 'private_note.read', 'private_note.save', 'private_fields.read', 'private_profile.read', 'private_profile.save')


class WorkspaceAdminRoles:
    def __init__(self, associations):
        self.service, self.verifier = associations.service, associations.verifier

    def scope(self, table, room):
        return (table.c.namespace == self.service.namespace, table.c.server_name == self.verifier.server_name, table.c.room_id == room)

    def state(self, token, room):
        actor = self.verifier.verify(token, room)
        events = self.verifier.transport('/rooms/' + quote(room, safe='') + '/state', token)
        if not isinstance(events, list): raise OrgError('WORKSPACE_UNAVAILABLE', 503)
        members = {}
        powers = []
        for event in events:
            if not isinstance(event, dict) or not isinstance(event.get('content'), dict): raise OrgError('WORKSPACE_UNAVAILABLE', 503)
            if event.get('type') == 'm.room.power_levels' and event.get('state_key') == '': powers.append(event.get('event_id'))
            if event.get('type') == 'm.room.member' and event['content'].get('membership') == 'join':
                address = self.verifier.address(event.get('state_key'))
                if address:
                    if address in members or not isinstance(event.get('event_id'), str) or not event['event_id']: raise OrgError('WORKSPACE_UNAVAILABLE', 503)
                    members[address] = event['event_id']
        if len(powers) != 1 or powers[0] != actor.get('power_event') or members.get(actor['address']) != actor.get('membership_event'):
            raise OrgError('FORBIDDEN', 403)
        return actor, members

    def _rows(self, conn, room):
        if not conn.execute(select(workspace_link.c.organization_id).where(*self.scope(workspace_link, room))).first():
            raise OrgError('WORKSPACE_ASSOCIATION_REQUIRED', 409)
        rows = list(conn.execute(select(roles).where(*self.scope(roles, room))).mappings())
        return [(row, json.loads(row['definition'])) for row in rows]

    @staticmethod
    def effective(definition, actor, members):
        return bool(definition and definition['power_event'] == actor['power_event'] and
                    definition['grantor_event'] == members.get(definition['grantor']) and
                    definition['members'].get(actor['address']) == actor['membership_event'])

    def access(self, token, room):
        actor, members = self.state(token, room)
        with self.service.engine.connect() as conn:
            rows = self._rows(conn, room)
        result = [{'id': row['id'], 'name': definition['name'], 'permissions': definition['permissions'], 'targets': definition['targets']}
                  for row, definition in rows if self.effective(definition, actor, members)]
        latest, current = self.state(token, room)
        if latest != actor or current != members: raise OrgError('FORBIDDEN', 403)
        return {'manager': actor['manager'], 'roles': result}

    def require(self, token, room, permission, target=None):
        actor, members = self.state(token, room)
        if actor['manager']: return actor
        with self.service.engine.connect() as conn:
            rows = self._rows(conn, room)
        allowed = any(self.effective(d, actor, members) and permission in d['permissions'] and
                      (target is None or d['targets'] == 'all' or target in d['targets']) for _, d in rows)
        if not allowed: raise OrgError('FORBIDDEN', 403)
        return actor

    def listing(self, token, room):
        actor, members = self.state(token, room)
        if not actor['manager']: raise OrgError('FORBIDDEN', 403)
        with self.service.engine.connect() as conn: rows = self._rows(conn, room)
        result = []
        for row, d in rows:
            if d:
                result.append({'id': row['id'], 'revision': row['revision'], 'name': d['name'], 'permissions': d['permissions'],
                    'members': list(d['members']), 'targets': d['targets'], 'active': d['power_event'] == actor['power_event'] and
                    d['grantor_event'] == members.get(d['grantor']) and all(members.get(key) == value for key, value in d['members'].items())})
        if self.state(token, room) != (actor, members): raise OrgError('FORBIDDEN', 403)
        return {'roles': result, 'members': sorted(members), 'permissions': list(PERMISSIONS)}

    def save(self, token, room, identifier, revision, definition):
        if (not isinstance(identifier, str) or not re.fullmatch(r'[0-9a-f]{32}', identifier) or
                not isinstance(revision, str) or not re.fullmatch(r'(?:[0-9a-f]{32})?', revision)):
            raise OrgError('INVALID_REQUEST')
        actor, members = self.state(token, room)
        if not actor['manager']: raise OrgError('FORBIDDEN', 403)
        if definition is not None:
            if type(definition) is not dict or set(definition) != {'name', 'permissions', 'members', 'targets'}: raise OrgError('INVALID_REQUEST')
            name, permissions, assigned, targets = (definition[k] for k in ('name', 'permissions', 'members', 'targets'))
            if not isinstance(name, str) or not name.strip() or len(name) > 80 or re.search(r'[\x00-\x1f\x7f\ud800-\udfff]', name): raise OrgError('INVALID_REQUEST')
            if type(permissions) is not list or not 1 <= len(permissions) <= len(PERMISSIONS) or any(type(p) is not str or p not in PERMISSIONS for p in permissions) or len(set(permissions)) != len(permissions): raise OrgError('INVALID_REQUEST')
            if type(assigned) is not list or not 1 <= len(assigned) <= 50 or any(type(a) is not str or a not in members for a in assigned) or len(set(assigned)) != len(assigned): raise OrgError('INVALID_REQUEST')
            if targets != 'all' and (type(targets) is not list or not 1 <= len(targets) <= 200 or any(type(a) is not str or a not in members for a in targets) or len(set(targets)) != len(targets)): raise OrgError('INVALID_REQUEST')
            if any(p in permissions for p in ('audit.read', 'applications.review', 'channels.archive', 'members.remove')) and targets != 'all': raise OrgError('INVALID_REQUEST')
            for write, read in [('private_note.save', 'private_note.read'), ('private_profile.save', 'private_profile.read')]:
                if write in permissions and read not in permissions: raise OrgError('INVALID_REQUEST')
            if any(p.startswith('private_profile.') for p in permissions) and 'private_fields.read' not in permissions: raise OrgError('INVALID_REQUEST')
            definition = {**definition, 'name': name.strip(), 'members': {a: members[a] for a in assigned}, 'grantor': actor['address'],
                          'grantor_event': actor['membership_event'], 'power_event': actor['power_event']}
        with self.service.engine.begin() as conn:
            if conn.execute(update(workspace_link).where(*self.scope(workspace_link, room)).values(prepared_at=workspace_link.c.prepared_at)).rowcount != 1:
                raise OrgError('WORKSPACE_ASSOCIATION_REQUIRED', 409)
            rows = self._rows(conn, room)
            previous = next((row for row, _ in rows if row['id'] == identifier), None)
            if revision != (previous['revision'] if previous else ''): raise OrgError('ADMIN_ROLE_CONFLICT', 409)
            if not previous and definition is None: raise OrgError('ADMIN_ROLE_LIMIT', 409)
            # Tombstones retain conflict protection but do not consume role capacity.
            # Recreating a tombstone consumes a slot just like creating a new ID.
            previous_definition = next((d for row, d in rows if row['id'] == identifier), None)
            if definition is not None and previous_definition is None and sum(d is not None for _, d in rows) >= 100:
                raise OrgError('ADMIN_ROLE_LIMIT', 409)
            if self.state(token, room) != (actor, members): raise OrgError('FORBIDDEN', 403)
            values = {'revision': uuid.uuid4().hex, 'definition': json.dumps(definition, ensure_ascii=True), 'updated_at': int(self.service.clock())}
            if previous: conn.execute(update(roles).where(*self.scope(roles, room), roles.c.id == identifier).values(**values))
            else: conn.execute(insert(roles).values(namespace=self.service.namespace, server_name=self.verifier.server_name, room_id=room, id=identifier, **values))
            if self.state(token, room) != (actor, members): raise OrgError('FORBIDDEN', 403)
            return {'id': identifier, 'revision': values['revision'], 'deleted': definition is None}
