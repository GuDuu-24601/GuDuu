# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Explicit, version-checked publication of a saved proposal; never calls AI."""
import hashlib
import uuid
from sqlalchemy import insert, select, update
from .channel_ai_schema import reply_publications as table, turns, executions, conversations
from .channel_ai_reply_source import current_matrix
from .service import OrgError


def body_text(result):
    text = result['reply']
    p = result.get('plan')
    if p:
        text += '\n\n' + p['goal'] + '\n' + p['summary']
        for i, step in enumerate(p['steps'], 1):
            text += '\n\n' + str(i) + '. ' + step['title'] + '\n' + step['output']
        text += '\n\n' + p['acceptance']
        for question in p['questions']:
            text += '\n' + question
    return text


class ReplyPublications:
    def __init__(self, revisions):
        self.r, self.c = revisions, revisions.c

    def seal(self, row, value):
        return self.c.seal(dict(row, id='reply-publication:' + row['id']), value)

    def open(self, row):
        return self.c.open(dict(row, id='reply-publication:' + row['id']))

    def rows(self, conn, room, channel, target):
        return conn.execute(select(table).where(*self.c.where(table, room, channel), table.c.target == target)
            .order_by(table.c.sequence).limit(20)).mappings().all()

    def view(self, token, room, channel, kind, event, source, target):
        with self.c.engine.connect() as conn:
            rows = self.rows(conn, room, channel, target)
            versions = [dict(id=row['id'], status=row['status'], at=row['created_at'], **self.open(row)) for row in rows]
            current = source['answer']
            if kind == 'task':
                identity = hashlib.sha256(event.encode()).hexdigest()[:32]
                row = conn.execute(select(turns).where(*self.c.where(turns, room, channel), turns.c.id == identity)).mappings().first()
                current = self.c.open(row)['result'] if row else current
        native = ''
        if kind == 'matrix':
            current, native = current_matrix(self.c, token, channel, event)
        return dict(current_answer=current, original_answer=source['answer'], native_version=native,
            published_version=versions[-1]['id'] if versions else '',
            publications=[dict(id=v['id'], status=v['status'], at=v['at'], result=v['result']) for v in versions])

    def apply(self, token, room, channel, kind, event, proposal, revision, source_digest, base_version, native_version):
        if any(type(v) is not str or len(v) > 255 for v in (proposal, revision, source_digest, base_version, native_version)):
            raise OrgError('INVALID_REQUEST')
        snap, source, digest, target = self.r.scope(token, room, channel, kind, event, True)
        if digest != source_digest:
            raise OrgError('TASK_CHANGED', 409)
        with self.c.engine.begin() as conn:
            self.c.lock(conn, room, channel)
            publications = self.rows(conn, room, channel, target)
            existing = next((v for v in publications if v['id'] == proposal), None)
            if existing:
                document = self.open(existing)
                if existing['actor'] != snap['actor']:
                    raise OrgError('FORBIDDEN', 403)
                if existing['status'] == 'succeeded':
                    return {'applied': True}
                if publications[-1]['id'] != proposal:
                    raise OrgError('TASK_CHANGED', 409)
                row = dict(existing)
            else:
                if any(v['status'] != 'succeeded' for v in publications):
                    raise OrgError('REPLY_PUBLISH_PENDING', 409)
                if (publications[-1]['id'] if publications else '') != base_version:
                    raise OrgError('TASK_CHANGED', 409)
                revisions = self.r.rows(conn, room, channel, target)
                if not revisions or revisions[-1]['id'] != revision:
                    raise OrgError('TASK_CHANGED', 409)
                successful = [v for v in revisions if v['status'] == 'succeeded']
                if not successful or successful[-1]['id'] != proposal:
                    raise OrgError('TASK_CHANGED', 409)
                saved = self.r.open(successful[-1])
                if saved['source_digest'] != digest or saved['context_digest'] != self.c.context.effective(conn, room, channel, snap)[0]:
                    raise OrgError('TASK_CHANGED', 409)
                current = source['answer']
                if kind == 'matrix':
                    current, live_native = current_matrix(self.c, token, channel, event)
                    if live_native != native_version or not getattr(self.c, 'reply_publish', None):
                        raise OrgError('TASK_CHANGED', 409)
                row = dict(**self.c.values(room, channel), id=proposal, target=target, sequence=len(publications)+1,
                    actor=snap['actor'], status='pending', created_at=int(self.c.clock()))
                document = dict(result=saved['result'], original=source['answer'], before=current,
                    native_version=native_version, source_digest=digest, context_digest=saved['context_digest'])
                conn.execute(insert(table).values(**row, document=self.seal(row, document)))
            # A retry is only of the exact saved publication. New proposals remain blocked.
            if self.c.authority.snapshot(token, room, channel, write=True) != snap:
                raise OrgError('TASK_CHANGED', 409)
            if document['context_digest'] != self.c.context.effective(conn, room, channel, snap)[0]:
                raise OrgError('TASK_CHANGED', 409)
            if kind == 'task':
                identity = hashlib.sha256(event.encode()).hexdigest()[:32]
                if conn.execute(select(executions.c.turn_id).where(*self.c.where(executions, room, channel), executions.c.turn_id == identity)).first():
                    raise OrgError('REPLY_PLAN_ALREADY_CONFIRMED', 409)
                original = conn.execute(select(turns).where(*self.c.where(turns, room, channel), turns.c.id == identity)).mappings().one()
                saved = self.c.open(original)
                saved.setdefault('original_result', saved['result'])
                saved['result'] = document['result']
                saved['reply_revision'] = proposal
                saved['context_digest'] = document['context_digest']
                conn.execute(update(turns).where(*self.c.where(turns, room, channel), turns.c.id == identity)
                    .values(binding=snap['fingerprint'], document=self.c.seal(original, saved)))
                conn.execute(update(conversations).where(*self.c.where(conversations, room, channel)).values(revision=uuid.uuid4().hex))
                conn.execute(update(table).where(*self.c.where(table, room, channel), table.c.id == proposal).values(status='succeeded'))
        if kind == 'matrix':
            receipt = self.c.reply_publish(token, channel, event, proposal, body_text(document['result']), document['native_version'])
            with self.c.engine.begin() as conn:
                self.c.lock(conn, room, channel)
                conn.execute(update(table).where(*self.c.where(table, room, channel), table.c.id == proposal)
                    .values(status='succeeded', document=self.seal(row, dict(document, receipt=receipt))))
        return {'applied': True}
