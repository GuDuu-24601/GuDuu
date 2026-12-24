# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Encrypted follow-up queue. Only an explicit canonical message claims an item."""
import re
from sqlalchemy import select, insert, update
from .channel_ai_agent_schema import inbox
from .channel_ai_schema import turns
from .service import OrgError


class TaskInbox:
    def __init__(self, service):
        self.service, self.c = service, service.conversation
        self.agent = service.agent

    def snapshot(self, token, room):
        snap = self.c.authority.snapshot(token, room, room, write=True)
        if not self.agent or not snap['personal'] or not snap['manager']:
            raise OrgError('FORBIDDEN', 403)
        return snap

    def rows(self, conn, room, snap):
        return conn.execute(select(inbox).where(*self.c.where(inbox, room, room),
            inbox.c.actor == snap['actor'], inbox.c.binding == snap['fingerprint']).order_by(
                inbox.c.created_at, inbox.c.id)).mappings().all()

    def owned(self, conn, room, task, snap):
        row = self.agent.row(conn, room, task)
        if not row or row['actor'] != snap['actor'] or row['binding'] != snap['fingerprint']:
            raise OrgError('FORBIDDEN', 403)
        data = self.c.open(row)
        if self.c.authority.audience(snap) != data['audience']:
            raise OrgError('TASK_CHANGED', 409)
        return row, data

    def release_guard(self, conn, room, data, snap):
        # Both the source task and latest task must be settled. An older card
        # cannot enqueue dispatch around another task's running/unknown state.
        latest = conn.execute(select(turns).where(*self.c.where(turns, room, room)).order_by(turns.c.sequence.desc()).limit(1)).mappings().first()
        targets = [data['task'], None]
        if latest:
            if latest['status'] in {'running', 'budget_paused', 'uncertain'}:
                raise OrgError('TASK_CHANGED', 409)
            turn = self.c.open(latest)
            if turn.get('task_intent') == 'plan':
                raise OrgError('TASK_CHANGED', 409)
            if turn.get('task_intent') in {'execute', 'confirm', 'continue'}:
                if not turn.get('semantic_target'):
                    raise OrgError('TASK_CHANGED', 409)
                targets.append(turn['semantic_target'])
        for task in targets:
            row, saved = self.owned(conn, room, task, snap)
            safe = row['state'] in {'delivered', 'accepted'} or row['state'] == 'stopped' and saved.get('terminal_stop_unknown') is False
            if not safe or saved.get('terminal_stop_unknown') or saved.get('billing') == 'unknown':
                raise OrgError('TASK_CHANGED', 409)

    def read(self, token, room):
        snap = self.snapshot(token, room)
        result = []
        with self.c.engine.connect() as conn:
            for row in self.rows(conn, room, snap):
                if row['state'] == 'cancelled':
                    continue
                data = self.c.open(row)
                # Audience changes must not disclose previously private drafts.
                if data['audience'] != self.c.authority.audience(snap):
                    continue
                available = False
                if row['state'] in {'queued', 'prepared'}:
                    try:
                        self.release_guard(conn, room, data, snap)
                        available = True
                    except OrgError:
                        pass
                result.append(dict(id=row['id'], state=row['state'], task=data['task'], text=data['text'],
                    order=data['order'], event=data.get('event'), can_send=available,
                    transaction='guduu-followup-' + row['id']))
        if self.snapshot(token, room) != snap:
            raise OrgError('TASK_CHANGED', 409)
        pending = [r for r in result if r['state'] in {'queued', 'prepared'}]
        first = min(pending, key=lambda r: r['order'])['id'] if pending else None
        for item in result:
            item['can_send'] = item['can_send'] and item['id'] == first
        return dict(items=sorted(result, key=lambda r: r['order'])[-100:])

    def change(self, token, room, action, identity, task=None, text=None):
        if type(identity) is not str or not re.fullmatch('[a-f0-9]{32}', identity):
            raise OrgError('INVALID_REQUEST')
        snap = self.snapshot(token, room)
        c = self.c
        with c.engine.begin() as conn:
            c.lock(conn, room, room)
            rows = self.rows(conn, room, snap)
            row = next((r for r in rows if r['id'] == identity), None)
            if action == 'add':
                if type(task) is not str or not re.fullmatch('[a-f0-9]{32}', task) or type(text) is not str or not 1 <= len(text.strip()) <= 4000 or '\x00' in text:
                    raise OrgError('INVALID_REQUEST')
                self.owned(conn, room, task, snap)
                if row:
                    old = c.open(row)
                    if old['task'] != task or old['text'] != text.strip():
                        raise OrgError('TASK_REQUEST_CONFLICT', 409)
                else:
                    if len(rows) >= 100:
                        raise OrgError('TASK_RUN_CONTEXT_LIMIT', 409)
                    base = dict(**c.values(room, room), id=identity, actor=snap['actor'], binding=snap['fingerprint'])
                    data = dict(task=task, text=text.strip(), audience=c.authority.audience(snap),
                                order=max((c.open(r)['order'] for r in rows), default=0) + 1)
                    conn.execute(insert(inbox).values(**base, state='queued', created_at=int(c.clock()), document=c.seal(base, data)))
            elif action in {'cancel', 'prepare'}:
                if not row:
                    raise OrgError('TASK_CHANGED', 409)
                data = c.open(row)
                if data['audience'] != c.authority.audience(snap):
                    raise OrgError('TASK_CHANGED', 409)
                if action == 'cancel':
                    if row['state'] not in {'queued', 'prepared', 'cancelled'}:
                        raise OrgError('TASK_CHANGED', 409)
                    state = 'cancelled'
                else:
                    if row['state'] not in {'queued', 'prepared'}:
                        raise OrgError('TASK_CHANGED', 409)
                    self.release_guard(conn, room, data, snap)
                    pending = [r for r in rows if r['state'] in {'queued', 'prepared'}]
                    if min(pending, key=lambda r: c.open(r)['order'])['id'] != identity:
                        raise OrgError('TASK_CHANGED', 409)
                    state = 'prepared'
                conn.execute(update(inbox).where(*c.where(inbox, room, room), inbox.c.id == identity).values(state=state))
            else:
                raise OrgError('INVALID_REQUEST')
            if self.snapshot(token, room) != snap:
                raise OrgError('TASK_CHANGED', 409)
        return self.read(token, room)

    def claim(self, conn, room, identity, text, event, snap):
        """Same room lock/transaction as natural turn insert: exactly one admission."""
        if not getattr(self.service, 'task_inbox_available', False):
            raise OrgError('DIALOGUE_UNAVAILABLE', 503)
        if type(identity) is not str or not re.fullmatch('[a-f0-9]{32}', identity):
            raise OrgError('INVALID_REQUEST')
        row = next((r for r in self.rows(conn, room, snap) if r['id'] == identity), None)
        if not row or row['state'] != 'prepared':
            raise OrgError('TASK_CHANGED', 409)
        data = self.c.open(row)
        if data['text'] != text or data['audience'] != self.c.authority.audience(snap):
            raise OrgError('TASK_CHANGED', 409)
        self.release_guard(conn, room, data, snap)
        data['event'] = event
        conn.execute(update(inbox).where(*self.c.where(inbox, room, room), inbox.c.id == identity).values(
            state='submitted', document=self.c.seal(row, data)))
