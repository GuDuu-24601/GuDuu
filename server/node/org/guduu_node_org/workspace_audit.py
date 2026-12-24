# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Bounded metadata for verified organization service operations; never request bodies."""
import re
import uuid
from sqlalchemy import insert, select, update, or_, and_, func
from sqlalchemy.exc import SQLAlchemyError
from .schema import workspace_link, workspace_audit as audit
from .service import OrgError

ACTIONS = frozenset({'task.code.generate', 'task.hosting.pause', 'task.hosting.resume'} | {'handover.' + action for action in ('offer', 'accept', 'decline', 'cancel', 'step')} |
                    {'task.dispatch.' + action for action in ('prepare', 'confirm', 'advance', 'cancel')} |
                    {'task.coding.' + action for action in ('source', 'prepare', 'register', 'execute', 'stop', 'policy')} |
                    {'channel_invite.' + action for action in ('create', 'pause', 'resume', 'revoke', 'approve', 'reject', 'inspect')} |
                    {'exit.' + action for action in ('start', 'step', 'stop')} |
                    {'removal.' + action for action in ('start', 'step', 'stop')} |
                    {'task.review', 'task.run', 'task.artifact', 'task.model', 'task.plan', 'task.permit_prepare', 'task.permit_request', 'ai_settings.save', 'admin_role.save', 'admin_role.delete', 'delegation.grant', 'delegation.revoke', 'private_note.read', 'private_note.save',
                     'invite_code.create', 'invite_code.revoke', 'application.approve', 'application.reject', 'application.inspect',
                     'private_fields.read', 'private_fields.configure', 'private_profile.read', 'private_profile.save',
                     'channel.archive', 'channel.restore', 'channel.inspect', 'channel.recovery_request', 'channel.recovery_cancel',
                     'department_enrollment.step', 'department_enrollment.inspect', 'department_automation.enable', 'department_automation.pause', 'department_automation.revoke', 'sync_identity.create', 'sync_identity.disable', 'department_sync.unlink', 'department_sync.start', 'department_sync.step', 'department_sync.inspect', 'department_sync.stop',
                     'execution.submit', 'execution.repair', 'execution.run', 'execution.inspect', 'execution.cancel',
                     'file.upload', 'file.read', 'file.forward'})


class WorkspaceAudit:
    def __init__(self, associations):
        self.service, self.verifier = associations.service, associations.verifier
        from .workspace_admin_roles import WorkspaceAdminRoles
        self.roles = WorkspaceAdminRoles(associations)
        self.service.engine.hide_parameters = True

    def _scope(self, table, room):
        return (table.c.namespace == self.service.namespace,
                table.c.server_name == self.verifier.server_name, table.c.room_id == room)

    def _finish(self, room, entry, status):
        try:
            with self.service.engine.begin() as conn:
                changed = conn.execute(update(audit).where(*self._scope(audit, room), audit.c.id == entry,
                    audit.c.status == 'pending').values(status=status, updated_at=int(self.service.clock())))
                if changed.rowcount != 1:
                    raise OrgError('AUDIT_RESULT_UNCERTAIN', 503)
        except SQLAlchemyError:
            raise OrgError('AUDIT_RESULT_UNCERTAIN', 503) from None

    def run(self, token, room, action, perform, *, known_errors=(), uncertain_codes=()):
        if action not in ACTIONS:
            raise OrgError('INVALID_REQUEST')
        # A verified person may attempt an action; the underlying service checks
        # membership/authority. Identity-only recording preserves exit recovery after
        # leaving the parent, and also records denied authenticated attempts.
        actor = self.verifier.identity(token, room)
        entry = uuid.uuid4().hex
        now = int(self.service.clock())
        try:
            with self.service.engine.begin() as conn:
                if not conn.execute(select(workspace_link.c.organization_id).where(*self._scope(workspace_link, room))).first():
                    raise OrgError('WORKSPACE_ASSOCIATION_REQUIRED', 409)
                conn.execute(insert(audit).values(namespace=self.service.namespace, server_name=self.verifier.server_name,
                    room_id=room, id=entry, actor=actor, action=action, status='pending', created_at=now, updated_at=now))
        except SQLAlchemyError:
            raise OrgError('AUDIT_UNAVAILABLE', 503) from None
        try:
            result = perform()
        except OrgError as exc:
            self._finish(room, entry, 'uncertain' if exc.code in uncertain_codes or exc.code == 'TASK_AI_UNCERTAIN' else 'not_completed')
            raise
        except known_errors:
            self._finish(room, entry, 'not_completed')
            raise
        except Exception:
            # The operation may already have reached an external service. Do not
            # mislabel it failed or replay it. No raw exception is persisted.
            self._finish(room, entry, 'uncertain')
            raise OrgError('AUDIT_RESULT_UNCERTAIN', 503) from None
        self._finish(room, entry, 'completed')
        return result

    def read(self, token, room, cursor=None, *, filters=None):
        filters = {} if filters is None else filters
        if type(filters) is not dict or set(filters) - {'actor', 'action', 'status', 'from', 'through'}:
            raise OrgError('INVALID_REQUEST')
        from guduu_identity.address import is_account_address
        if ('actor' in filters and (not isinstance(filters['actor'], str) or not is_account_address(filters['actor']))
                or 'action' in filters and (not isinstance(filters['action'], str) or filters['action'] not in ACTIONS)
                or 'status' in filters and filters['status'] not in ('pending', 'completed', 'not_completed', 'uncertain')):
            raise OrgError('INVALID_REQUEST')
        for key in ('from', 'through'):
            if key in filters and (type(filters[key]) is not int or not 0 <= filters[key] <= 253402300799):
                raise OrgError('INVALID_REQUEST')
        if filters.get('from', 0) > filters.get('through', 253402300799):
            raise OrgError('INVALID_REQUEST')
        boundary = None
        if cursor is not None:
            if not isinstance(cursor, str) or not re.fullmatch(r'[0-9]{1,16}:[0-9a-f]{32}', cursor):
                raise OrgError('INVALID_REQUEST')
            stamp, entry = cursor.split(':'); boundary = (int(stamp), entry)
        actor = self.roles.require(token, room, 'audit.read')
        try:
            with self.service.engine.connect() as conn:
                if not conn.execute(select(workspace_link.c.organization_id).where(*self._scope(workspace_link, room))).first():
                    raise OrgError('WORKSPACE_ASSOCIATION_REQUIRED', 409)
                query = select(audit).where(*self._scope(audit, room))
                for key in ('actor', 'action', 'status'):
                    if key in filters: query = query.where(audit.c[key] == filters[key])
                if 'from' in filters: query = query.where(audit.c.created_at >= filters['from'])
                if 'through' in filters: query = query.where(audit.c.created_at <= filters['through'])
                if boundary:
                    query = query.where(or_(audit.c.created_at < boundary[0], and_(audit.c.created_at == boundary[0], audit.c.id < boundary[1])))
                rows = list(conn.execute(query.order_by(audit.c.created_at.desc(), audit.c.id.desc()).limit(51)).mappings())
                latest = self.roles.require(token, room, 'audit.read')
                if latest['address'] != actor['address']:
                    raise OrgError('FORBIDDEN', 403)
                public = [{key: row[key] for key in ('id', 'actor', 'action', 'status', 'created_at', 'updated_at')} for row in rows[:50]]
                next_cursor = str(rows[49]['created_at']) + ':' + rows[49]['id'] if len(rows) > 50 else None
                return {'rows': public, 'next': next_cursor}
        except SQLAlchemyError:
            raise OrgError('AUDIT_UNAVAILABLE', 503) from None

    def summary(self, token, room, days):
        if type(days) is not int or days not in (7, 30):
            raise OrgError('INVALID_REQUEST')
        actor = self.roles.require(token, room, 'audit.read')
        now = int(self.service.clock())
        first = (now // 86400 - days + 1) * 86400
        statuses = ('pending', 'completed', 'not_completed', 'uncertain')
        daily = {first + index * 86400: {'start': first + index * 86400, 'total': 0, **dict.fromkeys(statuses, 0)} for index in range(days)}
        try:
            with self.service.engine.connect() as conn:
                if not conn.execute(select(workspace_link.c.organization_id).where(*self._scope(workspace_link, room))).first():
                    raise OrgError('WORKSPACE_ASSOCIATION_REQUIRED', 409)
                # Integer UTC day buckets work identically in SQLite/PostgreSQL;
                # aggregate in SQL, not by truncating the paginated audit view.
                day = audit.c.created_at - audit.c.created_at % 86400
                query = select(day.label('day'), audit.c.status, func.count().label('count')).where(
                    *self._scope(audit, room), audit.c.created_at >= first, audit.c.created_at <= now
                ).group_by(day, audit.c.status)
                for stamp, status, count in conn.execute(query):
                    if status not in statuses or int(stamp) not in daily:
                        raise OrgError('AUDIT_UNAVAILABLE', 503)
                    daily[int(stamp)][status] = count
                    daily[int(stamp)]['total'] += count
                latest = self.roles.require(token, room, 'audit.read')
                if latest['address'] != actor['address']:
                    raise OrgError('FORBIDDEN', 403)
                return {'timezone': 'UTC', 'through': now, 'days': list(daily.values())}
        except SQLAlchemyError:
            raise OrgError('AUDIT_UNAVAILABLE', 503) from None
