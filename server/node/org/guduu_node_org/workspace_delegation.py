# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Workspace-scoped delegation foundation, not an autonomous task executor.

Human consent uses a request-scoped session. A trusted host must authenticate an
AI before supplying Actor to authorize(); HTTP payloads cannot supply an Actor.
The only operation is organization summary read, never messages or management.
"""
import uuid

from sqlalchemy import insert, select, update, func
from guduu_identity.address import is_account_address

from .schema import workspace_delegation as grants, workspace_link, workspace_exit, workspace_handover, workspace_removal
from .service import OrgError, READ


def revoke_workspace_grants(conn, namespace, server_name, room, subjects):
    conn.execute(update(grants).where(
        grants.c.namespace == namespace, grants.c.server_name == server_name,
        grants.c.room_id == room, grants.c.subject.in_(subjects), grants.c.status == 'active',
    ).values(status='revoked'))


class WorkspaceDelegations:
    def __init__(self, associations):
        self.service = associations.service
        self.verifier = associations.verifier

    def _scope(self, table, room):
        return (table.c.namespace == self.service.namespace,
                table.c.server_name == self.verifier.server_name, table.c.room_id == room)

    def _lock(self, conn, room):
        if conn.execute(update(workspace_link).where(*self._scope(workspace_link, room))
                        .values(prepared_at=workspace_link.c.prepared_at)).rowcount != 1:
            raise OrgError('WORKSPACE_ASSOCIATION_REQUIRED', 409)

    def _transition(self, conn, room, address):
        if conn.execute(select(workspace_removal.c.id).where(*self._scope(workspace_removal, room),
                workspace_removal.c.target == address, workspace_removal.c.status == 'executing')).first():
            raise OrgError('REMOVAL_PENDING', 409)
        if conn.execute(select(workspace_exit.c.id).where(*self._scope(workspace_exit, room),
                workspace_exit.c.subject == address, workspace_exit.c.status == 'executing')).first():
            raise OrgError('EXIT_PENDING', 409)
        if conn.execute(select(workspace_handover.c.id).where(*self._scope(workspace_handover, room),
                workspace_handover.c.status.in_(['accepted', 'executing']))).first():
            raise OrgError('HANDOVER_PENDING', 409)

    def _status(self, row, actor):
        if row['status'] != 'active':
            return row['status']
        if row['expires_at'] <= int(self.service.clock()):
            return 'expired'
        if (self.service.subject_kind(row['agent']) != 'ai'
                or row['membership_event'] != actor['membership_event']
                or row['power_event'] != actor['power_event']
                or row['kind'] == 'organization' and not actor['manager']):
            return 'invalidated'
        return 'active'

    def _public(self, row, actor):
        return {key: row[key] for key in ('id', 'agent', 'kind', 'expires_at')} | {
            'operations': [READ], 'status': self._status(row, actor)}

    def inspect(self, token, room):
        actor = self.verifier.verify(token, room)
        with self.service.engine.connect() as conn:
            linked = conn.execute(select(workspace_link.c.organization_id).where(*self._scope(workspace_link, room))).first()
            rows = conn.execute(select(grants).where(*self._scope(grants, room), grants.c.subject == actor['address'])
                                .order_by(grants.c.created_at.desc(), grants.c.id.desc()).limit(100)).mappings().all()
        return {'linked': bool(linked), 'can_authorize_organization': actor['manager'],
                'execution_available': False, 'grants': [self._public(row, actor) for row in rows]}

    def grant(self, token, room, *, agent, kind, seconds):
        if (not is_account_address(agent) or self.service.subject_kind(agent) != 'ai'):
            raise OrgError('INVALID_DELEGATION_IDENTITY', 403)
        if kind not in ('user', 'organization') or type(seconds) is not int or not 1 <= seconds <= 86400:
            raise OrgError('INVALID_REQUEST')
        # Validate syntax and authentication before obtaining the organization lock.
        address = self.verifier.identity(token, room)
        with self.service.engine.begin() as conn:
            self._lock(conn, room)
            actor = self.verifier.verify(token, room)
            if actor['address'] != address or kind == 'organization' and not actor['manager']:
                raise OrgError('FORBIDDEN', 403)
            self._transition(conn, room, address)
            # Missing event identities cannot safely distinguish rejoining members.
            for field in ('membership_event', 'power_event'):
                if not isinstance(actor[field], str) or not 1 <= len(actor[field]) <= 255:
                    raise OrgError('WORKSPACE_UNAVAILABLE', 503)
            now = int(self.service.clock())
            count = conn.scalar(select(func.count()).select_from(grants).where(*self._scope(grants, room),
                grants.c.subject == address, grants.c.status == 'active', grants.c.expires_at > now))
            if count >= 10:
                raise OrgError('DELEGATION_LIMIT', 409)
            # Never extend an existing grant implicitly. Each approval is its own receipt.
            identifier = uuid.uuid4().hex
            conn.execute(insert(grants).values(namespace=self.service.namespace, server_name=self.verifier.server_name,
                room_id=room, id=identifier, subject=address, agent=agent, kind=kind,
                membership_event=actor['membership_event'], power_event=actor['power_event'],
                created_at=now, expires_at=now + seconds, status='active'))
            row = conn.execute(select(grants).where(*self._scope(grants, room), grants.c.id == identifier)).mappings().one()
            return self._public(row, actor)

    def revoke(self, token, room, identifier):
        # Former members may revoke their own records without reading organization data.
        address = self.verifier.identity(token, room)
        with self.service.engine.begin() as conn:
            self._lock(conn, room)
            match = (*self._scope(grants, room), grants.c.id == identifier, grants.c.subject == address)
            if not conn.execute(select(grants.c.id).where(*match)).first():
                raise OrgError('NOT_FOUND', 404)
            conn.execute(update(grants).where(*match).values(status='revoked'))
        return {'revoked': True}

    def authorize(self, token, room, actor, operation):
        """Point-in-time host check. Not a transferable permission or execution API.

The host must independently authenticate actor.subject. token belongs to the
consenting human's current request; it must never be saved or given to the AI.
"""
        self.service._actor(actor)
        if actor.acting_for is None or operation != READ:
            raise OrgError('FORBIDDEN', 403)
        with self.service.engine.begin() as conn:
            self._lock(conn, room)
            human = self.verifier.verify(token, room)
            if human['address'] != actor.acting_for:
                raise OrgError('FORBIDDEN', 403)
            self._transition(conn, room, human['address'])
            rows = conn.execute(select(grants).where(*self._scope(grants, room),
                grants.c.subject == actor.acting_for, grants.c.agent == actor.subject,
                grants.c.status == 'active')).mappings().all()
            if not any(self._status(row, human) == 'active' for row in rows):
                raise OrgError('FORBIDDEN', 403)
