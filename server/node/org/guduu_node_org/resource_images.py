# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Bounded private raster objects encrypted in the existing context store."""
import base64
import hashlib
import uuid
from sqlalchemy import select, update, func
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from .channel_ai_schema import contexts
from .channel_ai_context import empty, text
from .space_resources import identity
from .service import OrgError

MAX_IMAGE = 2 * 1024 * 1024
MAX_IMAGES = 48


class ResourceImages:
    def __init__(self, resources):
        self.r, self.c = resources, resources.c

    @staticmethod
    def mime(raw):
        if raw.startswith(b'\x89PNG\r\n\x1a\n'):
            return 'image/png'
        if raw.startswith(b'\xff\xd8\xff'):
            return 'image/jpeg'
        if raw[:6] in {b'GIF87a', b'GIF89a'}:
            return 'image/gif'
        if raw[:4] == b'RIFF' and raw[8:12] == b'WEBP':
            return 'image/webp'
        raise OrgError('FILE_INVALID', 400)

    def image_key(self, scope, iid):
        return scope, 'resource-image:' + identity(iid)

    def load(self, conn, scope, iid):
        key = self.image_key(scope, iid)
        row = conn.execute(select(contexts).where(*self.c.where(contexts, *key))).mappings().first()
        if row is None:
            raise OrgError('FILE_NOT_FOUND', 404)
        return self.c.open(dict(row, id='context', actor='context'))

    def validate(self, conn, token, room, channel, snap, images):
        key = self.r.context.key(room, channel, snap, 'space')
        _, data = self.r.context.load(conn, key)
        linked = {i for p in self.r.state(data)['knowledge'] for i in p['images']}
        for iid in images:
            image = self.load(conn, key[0], iid)
            if iid not in linked and (image['actor'] != snap['actor'] or image['binding'] != self.r.binding(snap, snap['actor'])):
                raise OrgError('FORBIDDEN', 403)

    def upload(self, token, room, channel, iid, filename, raw):
        identity(iid)
        filename = text(filename, 120)
        if not filename or type(raw) is not bytes or not 0 < len(raw) <= MAX_IMAGE:
            raise OrgError('FILE_INVALID', 400)
        mime = self.mime(raw)
        snap = self.r.snapshot(token, room, channel, 'knowledge')
        key = self.r.context.key(room, channel, snap, 'space')
        digest = hashlib.sha256(raw).hexdigest()
        with self.c.engine.begin() as conn:
            constructor = pg_insert if conn.dialect.name == 'postgresql' else sqlite_insert
            base = dict(**self.c.values(*key), id='context', actor='context')
            conn.execute(constructor(contexts).values(**self.c.values(*key), revision='', document=self.c.seal(base, empty())).on_conflict_do_nothing())
            conn.execute(update(contexts).where(*self.c.where(contexts, *key)).values(revision=contexts.c.revision))
            _, data = self.r.context.load(conn, key)
            if not self.r.editable(snap, self.r.state(data), 'knowledge'):
                raise OrgError('FORBIDDEN', 403)
            ikey = self.image_key(key[0], iid)
            old = conn.execute(select(contexts).where(*self.c.where(contexts, *ikey))).mappings().first()
            if old:
                image = self.c.open(dict(old, id='context', actor='context'))
                if image['actor'] != snap['actor'] or image['binding'] != self.r.binding(snap, snap['actor']) or image['digest'] != digest or image['filename'] != filename:
                    raise OrgError('TASK_CHANGED', 409)
            else:
                count = conn.execute(select(func.count()).select_from(contexts).where(*self.c.where(contexts, key[0], None), contexts.c.channel.like('resource-image:%'))).scalar_one()
                if count >= MAX_IMAGES:
                    raise OrgError('FILE_QUOTA', 409)
                image = dict(id=iid, filename=filename, mime=mime, size=len(raw), digest=digest,
                    actor=snap['actor'], binding=self.r.binding(snap, snap['actor']), content=base64.b64encode(raw).decode())
                ibase = dict(**self.c.values(*ikey), id='context', actor='context')
                conn.execute(constructor(contexts).values(**self.c.values(*ikey), revision=uuid.uuid4().hex, document=self.c.seal(ibase, image)))
            if self.r.snapshot(token, room, channel, 'knowledge') != snap:
                raise OrgError('TASK_CHANGED', 409)
        return {k: image[k] for k in ('id', 'filename', 'mime', 'size')}

    def download(self, token, room, channel, iid):
        snap = self.r.snapshot(token, room, channel, 'knowledge')
        key = self.r.context.key(room, channel, snap, 'space')
        with self.c.engine.begin() as conn:
            conn.execute(update(contexts).where(*self.c.where(contexts, *key)).values(revision=contexts.c.revision))
            _, data = self.r.context.load(conn, key)
            state = self.r.state(data)
            image = self.load(conn, key[0], iid)
            linked = any(iid in p['images'] for p in state['knowledge'])
            own_draft = self.r.editable(snap, state, 'knowledge') and image['actor'] == snap['actor'] and image['binding'] == self.r.binding(snap, snap['actor'])
            if not linked and not own_draft:
                raise OrgError('FORBIDDEN', 403)
            raw = base64.b64decode(image['content'])
            if hashlib.sha256(raw).hexdigest() != image['digest']:
                raise OrgError('FILE_UNAVAILABLE', 503)
            if self.r.snapshot(token, room, channel, 'knowledge') != snap:
                raise OrgError('TASK_CHANGED', 409)
        return raw, image['mime']
