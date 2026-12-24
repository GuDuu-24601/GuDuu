# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Shared space posts and explicitly accepted, membership-bound edit invitations."""
import copy
import re
import uuid
from sqlalchemy import update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from .channel_ai_schema import contexts
from .channel_ai_context import empty, text
from .service import OrgError


def identity(value):
    if type(value) is not str or not re.fullmatch('[a-f0-9]{32}', value):
        raise OrgError('INVALID_REQUEST')
    return value


class SpaceResources:
    def __init__(self, context):
        self.context, self.c = context, context.c

    @staticmethod
    def state(data):
        return copy.deepcopy(data.get('_resources', {'rules': [], 'knowledge': [], 'grants': {}}))

    @staticmethod
    def binding(snap, actor):
        member = snap['members'].get(actor)
        if not member:
            return None
        # Organization membership survives switching channels, never leaving/rejoining.
        return member['bindings'] if snap['personal'] else member['bindings'][-1:]

    def editable(self, snap, state, kind):
        grant = state['grants'].get(kind, {}).get(snap['actor'], {})
        return snap['manager'] or (grant.get('status') == 'accepted' and
            grant.get('binding') == self.binding(snap, snap['actor']))

    def snapshot(self, token, room, channel, kind):
        if kind not in {'rules', 'knowledge'}:
            raise OrgError('INVALID_REQUEST')
        return self.c.authority.snapshot(token, room, channel)

    def authorize(self, token, room, channel, kind, write=False):
        snap = self.snapshot(token, room, channel, kind)
        key = self.context.key(room, channel, snap, 'space')
        with self.c.engine.connect() as conn:
            _, data = self.context.load(conn, key)
        if write and not self.editable(snap, self.state(data), kind):
            raise OrgError('FORBIDDEN', 403)
        return snap, key

    def read(self, token, room, channel, kind):
        snap = self.snapshot(token, room, channel, kind)
        with self.c.engine.connect() as conn:
            revision, data = self.context.load(conn, self.context.key(room, channel, snap, 'space'))
        state = self.state(data)
        grants = []
        for actor, grant in state['grants'].get(kind, {}).items():
            if self.binding(snap, actor) != grant['binding']:
                continue
            if snap['manager'] or actor == snap['actor']:
                grants.append(dict(actor=actor, name=snap['members'][actor]['name'],
                                   status=grant['status'], id=grant['id']))
        if self.snapshot(token, room, channel, kind) != snap:
            raise OrgError('TASK_CHANGED', 409)
        return dict(revision=revision, posts=state[kind], can_manage=snap['manager'],
                    can_edit=self.editable(snap, state, kind), actor=snap['actor'], collaborators=grants,
                    members=[dict(address=a, name=m['name']) for a, m in snap['members'].items()] if snap['manager'] else [])

    def mutate(self, token, room, channel, kind, revision, action, payload):
        snap = self.snapshot(token, room, channel, kind)
        if type(payload) is not dict or type(revision) is not str:
            raise OrgError('INVALID_REQUEST')
        key = self.context.key(room, channel, snap, 'space')
        with self.c.engine.begin() as conn:
            constructor = pg_insert if conn.dialect.name == 'postgresql' else sqlite_insert
            base = dict(**self.c.values(*key), id='context', actor='context')
            conn.execute(constructor(contexts).values(**self.c.values(*key), revision='',
                document=self.c.seal(base, empty())).on_conflict_do_nothing())
            conn.execute(update(contexts).where(*self.c.where(contexts, *key)).values(revision=contexts.c.revision))
            current, data = self.context.load(conn, key)
            if current != revision:
                raise OrgError('TASK_CHANGED', 409)
            state = self.state(data)
            posts = state[kind]
            grants = state['grants'].setdefault(kind, {})
            if action in {'invite', 'revoke'}:
                if not snap['manager']:
                    raise OrgError('FORBIDDEN', 403)
                if set(payload) != {'actor'} or type(payload['actor']) is not str:
                    raise OrgError('INVALID_REQUEST')
                actor = payload['actor']
                if actor == snap['actor'] or actor not in snap['members']:
                    raise OrgError('INVALID_REQUEST')
                if action == 'revoke':
                    grants.pop(actor, None)
                else:
                    previous = grants.get(actor, {})
                    if previous.get('binding') != self.binding(snap, actor) or previous.get('status') not in {'pending', 'accepted'}:
                        grants[actor] = dict(id=uuid.uuid4().hex, status='pending', binding=self.binding(snap, actor),
                                             invited_by=snap['actor'])
            elif action in {'accept', 'decline'}:
                if set(payload) != {'id'}:
                    raise OrgError('INVALID_REQUEST')
                grant = grants.get(snap['actor'], {})
                if (grant.get('id') != identity(payload['id']) or grant.get('status') != 'pending' or
                        grant.get('binding') != self.binding(snap, snap['actor'])):
                    raise OrgError('FORBIDDEN', 403)
                grant['status'] = 'accepted' if action == 'accept' else 'declined'
            elif action in {'upsert', 'toggle', 'comment'}:
                if action != 'comment' and not self.editable(snap, state, kind):
                    raise OrgError('FORBIDDEN', 403)
                post_id = identity(payload.get('id'))
                post = next((p for p in posts if p['id'] == post_id), None)
                if action == 'upsert':
                    if set(payload) != {'id', 'title', 'content', 'enabled', 'images'}:
                        raise OrgError('INVALID_REQUEST')
                    title, content = text(payload['title'], 120), text(payload['content'], 4000)
                    if not title or not content or type(payload['enabled']) is not bool or type(payload['images']) is not list:
                        raise OrgError('INVALID_REQUEST')
                    # Images are validated by the installed private resource image service.
                    images = payload['images']
                    if len(images) > 4 or len(set(identity(i) for i in images)) != len(images) or (kind == 'rules' and images):
                        raise OrgError('INVALID_REQUEST')
                    if images:
                        validator = getattr(self, 'validate_images', None)
                        if not validator:
                            raise OrgError('FILE_UNAVAILABLE', 503)
                        validator(conn, token, room, channel, snap, images)
                    if post is None:
                        if len(posts) >= 24:
                            raise OrgError('INVALID_REQUEST')
                        post = dict(id=post_id, author=snap['actor'], author_name=snap['members'][snap['actor']]['name'], comments=[], created_at=int(self.c.clock()))
                        posts.append(post)
                    post.update(title=title, content=content, enabled=payload['enabled'], images=images,
                                updated_at=int(self.c.clock()), version=uuid.uuid4().hex,
                                updated_by=snap['actor'], updated_by_name=snap['members'][snap['actor']]['name'])
                    if sum(len(p['content']) for p in posts) > 24000:
                        raise OrgError('INVALID_REQUEST')
                elif action == 'toggle':
                    if set(payload) != {'id', 'enabled'} or type(payload['enabled']) is not bool or post is None:
                        raise OrgError('INVALID_REQUEST')
                    post.update(enabled=payload['enabled'], version=uuid.uuid4().hex, updated_at=int(self.c.clock()))
                else:
                    if set(payload) != {'id', 'comment_id', 'content'} or post is None:
                        raise OrgError('INVALID_REQUEST')
                    cid, content = identity(payload['comment_id']), text(payload['content'], 2000)
                    if not content:
                        raise OrgError('INVALID_REQUEST')
                    old = next((c for c in post['comments'] if c['id'] == cid), None)
                    if old and (old['author'] != snap['actor'] or old['content'] != content):
                        raise OrgError('TASK_CHANGED', 409)
                    if not old:
                        if len(post['comments']) >= 100:
                            raise OrgError('INVALID_REQUEST')
                        post['comments'].append(dict(id=cid, content=content, author=snap['actor'],
                            name=snap['members'][snap['actor']]['name'], created_at=int(self.c.clock())))
            else:
                raise OrgError('INVALID_REQUEST')
            data['_resources'] = state
            conn.execute(update(contexts).where(*self.c.where(contexts, *key)).values(
                revision=uuid.uuid4().hex, document=self.c.seal(base, data)))
            if self.snapshot(token, room, channel, kind) != snap:
                raise OrgError('TASK_CHANGED', 409)
        return self.read(token, room, channel, kind)

    @staticmethod
    def ai_posts(data, kind):
        return [dict(id=p['id'], title=p['title'], content=p['content'], version=p['version'])
                for p in data.get('_resources', {}).get(kind, []) if p['enabled']]
