# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Personal authority adapter for the existing bounded task lifecycle."""
from types import SimpleNamespace
from sqlalchemy import update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from .workspace_channel_task import WorkspaceChannelTasks
from .personal_ai_schema import containers, table_map
from .service import OrgError


class PersonalAITasks(WorkspaceChannelTasks):
    table_map = table_map
    require_independent_reviewer = False

    def __init__(self, authority):
        self.authority = authority
        self.service, self.verifier = authority.tasks.service, authority.verifier
        self.lifecycle = SimpleNamespace(_lock=self._lock)

    def _lock(self, conn, room):
        constructor = pg_insert if conn.dialect.name == 'postgresql' else sqlite_insert
        conn.execute(constructor(containers).values(namespace=self.service.namespace,
            server_name=self.verifier.server_name, room_id=room).on_conflict_do_nothing())
        conn.execute(update(containers).where(*self._scope(containers, room)).values(room_id=containers.c.room_id))

    def _associated(self, conn, room):
        # _snapshot verifies the real Matrix channel before each task operation.
        # Absence here means an empty task, not an absent organization association.
        pass

    def _snapshot(self, token, room, channel):
        if room != channel:
            raise OrgError('CHANNEL_AI_SCOPE', 403)
        return self.authority.snapshot(token, room, channel, write=True)

    def _guard(self, conn, room, channel):
        if room != channel:
            raise OrgError('CHANNEL_AI_SCOPE', 403)

    def _plaintext(self, token, room, channel):
        self._snapshot(token, room, channel)

    def _allowed(self, snapshot, row):
        allowed = super()._allowed(snapshot, row)
        # A personal task belongs to the channel owner. Invited collaborators
        # can read it but do not inherit ownership by joining the channel.
        return allowed if snapshot['manager'] else []

    def change(self, token, room, channel, action, revision, request_id, payload):
        if action == 'create':
            snapshot = self._snapshot(token, room, channel)
            if (type(payload) is not dict or not snapshot['manager']
                    or any(payload.get(role) != snapshot['actor'] for role in ('owner', 'reviewer'))):
                raise OrgError('FORBIDDEN', 403)
        return super().change(token, room, channel, action, revision, request_id, payload)
