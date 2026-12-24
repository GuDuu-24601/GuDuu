# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Durable, member-bound task event notifications. No external messaging."""
import hashlib
import json
import re
from sqlalchemy import insert, select, and_, or_
from sqlalchemy.exc import SQLAlchemyError
from .schema import workspace_task_notification as notifications
notification_table = notifications
from .service import OrgError

KINDS = {'create': 'assigned', 'submit': 'review', 'reject': 'returned',
         'approve': 'completed', 'uncertain': 'uncertain'}


def record(tasks, conn, room, channel, row, action, event_id, created_at):
    notifications = tasks.table_map.get(notification_table, notification_table)
    if action not in KINDS:
        return
    definition, bindings = json.loads(row['definition']), json.loads(row['bindings'])
    roles = ['reviewer'] if action == 'submit' else ['owner'] if action in {'reject', 'uncertain'} else ['owner', 'reviewer']
    for role in roles:
        recipient = definition[role]
        key = hashlib.sha256(json.dumps([room, channel, action, event_id, recipient]).encode()).hexdigest()
        if conn.execute(select(notifications.c.id).where(
                *tasks._scope(notifications, room, channel), notifications.c.id == key)).first():
            continue
        conn.execute(insert(notifications).values(namespace=tasks.service.namespace,
            server_name=tasks.verifier.server_name, id=key, room_id=room, channel=channel,
            recipient=recipient, binding=json.dumps(bindings[role]), kind=KINDS[action],
            revision=row['revision'], created_at=created_at))


def listing(tasks, token, room, cursor=''):
    if type(cursor) is not str or cursor and not re.fullmatch(r'[0-9]{1,12}:[a-f0-9]{64}', cursor):
        raise OrgError('INVALID_REQUEST')
    actor = tasks.verifier.verify(token, room)
    try:
        with tasks.service.engine.connect() as conn:
            query = select(notifications).where(*tasks._scope(notifications, room),
                notifications.c.recipient == actor['address'])
            if cursor:
                stamp, key = cursor.split(':')
                query = query.where(or_(notifications.c.created_at < int(stamp), and_(
                    notifications.c.created_at == int(stamp), notifications.c.id < key)))
            rows = conn.execute(query.order_by(notifications.c.created_at.desc(),
                notifications.c.id.desc()).limit(21)).mappings().all()
            snapshots, result, last = {}, [], None
            for row in rows[:20]:
                channel = row['channel']
                # Bound remote membership work; the cursor continues after consumed rows.
                if channel not in snapshots:
                    if len(snapshots) >= 5:
                        break
                    try:
                        snapshots[channel] = tasks._snapshot(token, room, channel)
                    except OrgError as exc:
                        if exc.code not in {'FORBIDDEN', 'TASK_SCOPE'}:
                            raise
                        snapshots[channel] = None
                last = row
                snapshot = snapshots[channel]
                member = snapshot and snapshot['members'].get(actor['address'])
                if not member or member['bindings'] != json.loads(row['binding']):
                    continue
                result.append({key: row[key] for key in ('id', 'channel', 'kind', 'revision', 'created_at')})
            for channel, snapshot in snapshots.items():
                if snapshot is not None and tasks._snapshot(token, room, channel) != snapshot:
                    raise OrgError('TASK_CHANGED', 409)
            if tasks.verifier.verify(token, room) != actor:
                raise OrgError('TASK_CHANGED', 409)
            more = last is not None and (len(rows) > 20 or last['id'] != rows[-1]['id'])
            return {'items': result, 'next_cursor': f"{last['created_at']}:{last['id']}" if more else None}
    except SQLAlchemyError:
        raise OrgError('TASK_UNAVAILABLE', 503) from None
