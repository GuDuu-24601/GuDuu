# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Encrypted, idempotent delivery of saved process metadata. Never runs AI work."""
import time
from urllib.parse import quote
from guduu_personal.channel.channel_progress import PROCESS_EVENT
from guduu_personal.channel import channel_scope


def install(c):
    c.execute("""CREATE TABLE IF NOT EXISTS personal_channel_process_outbox (
        actor TEXT NOT NULL, room TEXT NOT NULL, run TEXT NOT NULL,
        sequence INTEGER NOT NULL, document TEXT NOT NULL,
        attempts INTEGER NOT NULL DEFAULT 0, next_at REAL NOT NULL,
        PRIMARY KEY(actor,room,run))""")


def aad(room, run):
    return 'channel-process-outbox:' + room + ':' + run


class ProcessOutbox:
    def __init__(self, app, actor, room, source, run, robot, scope):
        self.app, self.actor, self.room, self.source, self.run, self.robot, self.scope = app, actor, room, source, run, robot, scope

    def save(self, steps):
        value = dict(source=self.source, run=self.run, robot=self.robot, scope=self.scope, steps=steps)
        with self.app.database() as c:
            install(c)
            c.execute("""INSERT INTO personal_channel_process_outbox VALUES (?,?,?,?,?,0,?)
                ON CONFLICT(actor,room,run) DO UPDATE SET sequence=excluded.sequence,
                document=excluded.document, attempts=0, next_at=excluded.next_at
                WHERE excluded.sequence >= personal_channel_process_outbox.sequence""",
                (self.actor, self.room, self.run, len(steps),
                 self.app.seal(self.actor, aad(self.room, self.run), value), time.time() + 15))

    def acknowledge(self, steps):
        with self.app.database() as c:
            c.execute('DELETE FROM personal_channel_process_outbox WHERE actor=? AND room=? AND run=? AND sequence=?',
                (self.actor, self.room, self.run, len(steps)))


def drain(app, http, actor, owner, robot, guard):
    with app.database() as c:
        install(c)
        rows = c.execute('SELECT * FROM personal_channel_process_outbox WHERE actor=? AND next_at<=? ORDER BY next_at LIMIT 5',
                         (actor, time.time())).fetchall()
    for row in rows:
        # Back off even on a crash; the same transaction ID makes delivery idempotent.
        with app.database() as c:
            c.execute('UPDATE personal_channel_process_outbox SET attempts=attempts+1,next_at=? WHERE actor=? AND room=? AND run=? AND sequence=?',
                (time.time() + min(300, 15 * 2 ** min(row['attempts'], 5)), actor, row['room'], row['run'], row['sequence']))
        try:
            saved = app.unseal(actor, aad(row['room'], row['run']), row['document'])
            if saved['robot'] != robot or saved['run'] != row['run']:
                continue
            with app.database() as c:
                if not app.account(c, actor).get('enabled'):
                    continue
                binding = c.execute('SELECT document FROM personal_channel_bindings WHERE actor=? AND room=?', (actor, row['room'])).fetchone()
                if not binding:
                    continue
                binding = app.unseal(actor, 'channel:' + row['room'], binding['document'])
                if binding.get('state') != 'joined' or binding.get('owner') != owner or binding.get('user_id') != robot:
                    continue
            channel_scope.require_same(row['room'], guard(app, http, row['room'], owner, robot), saved['scope'])
            base = app.MATRIX + '/_matrix/client/v3/rooms/' + quote(row['room'], safe='')
            response = http.get(base + '/event/' + quote(saved['source'], safe=''), timeout=3)
            response.raise_for_status()
            source = response.json()
            if source.get('event_id') != saved['source'] or source.get('type') != 'm.room.message' or source.get('unsigned', {}).get('redacted_because') or 'org.matrix.self_destruct_after' in source.get('content', {}):
                continue
            # Recheck after reading the source, before publishing metadata.
            channel_scope.require_same(row['room'], guard(app, http, row['room'], owner, robot), saved['scope'])
            steps = saved['steps']
            http.put(base + '/send/' + PROCESS_EVENT + '/' + saved['run'] + '-process-' + steps[-1]['phase'],
                json={'version': 1, 'source': saved['source'], 'run': saved['run'], 'steps': steps,
                      'm.relates_to': {'rel_type': 'm.reference', 'event_id': saved['source']}}, timeout=3).raise_for_status()
            with app.database() as c:
                c.execute('DELETE FROM personal_channel_process_outbox WHERE actor=? AND room=? AND run=? AND sequence=?',
                          (actor, row['room'], row['run'], row['sequence']))
        except Exception:
            pass  # No raw errors, message contents or credentials in logs.
