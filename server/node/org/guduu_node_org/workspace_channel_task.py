# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Channel task lifecycle. No model execution or tool authorization is implied."""
import hashlib
import json
import re
import uuid
from sqlalchemy import insert, select, update, func
from sqlalchemy.exc import SQLAlchemyError
from .schema import workspace_channel_task as tasks, workspace_task_event as events
from .schema import workspace_link, workspace_channel_archive, workspace_exit
from .schema import workspace_task_plan as plans, workspace_task_ai_choice as choices, workspace_task_document_choice as document_choices
from .workspace_channel_archive import WorkspaceChannelArchive
from .service import OrgError
from . import task_plan_versions as plan_versions

TRANSITIONS = {
    'edit_plan': ({'draft'}, 'draft'),
    'confirm_plan': ({'draft'}, 'draft'),
    'clarify': ({'draft'}, 'draft'),
    'start': ({'draft'}, 'in_progress'),
    'block': ({'in_progress'}, 'blocked'),
    'resume': ({'blocked'}, 'in_progress'),
    'submit': ({'in_progress'}, 'in_review'),
    'approve': ({'in_review'}, 'completed'),
    'reject': ({'in_review'}, 'in_progress'),
    'cancel': ({'draft', 'in_progress', 'blocked', 'in_review'}, 'cancelled'),
    'archive': ({'completed', 'cancelled'}, 'archived'),
    'reopen': ({'completed', 'cancelled', 'archived'}, 'draft'),
}


def text(value, maximum, required=True):
    if (not isinstance(value, str) or len(value) > maximum or
            re.search(r'[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\ud800-\udfff]', value) or
            len(value.encode('utf-16-le')) > maximum * 2 or required and not value.strip()):
        raise OrgError('INVALID_REQUEST')
    return value.strip()


class WorkspaceChannelTasks:
    table_map = {}
    require_independent_reviewer = True
    def __init__(self, associations):
        self.service, self.verifier = associations.service, associations.verifier
        self.lifecycle = WorkspaceChannelArchive(associations)
        self.service.engine.hide_parameters = True

    def _associated(self, conn, room):
        if not conn.execute(select(workspace_link.c.room_id).where(*self._scope(workspace_link, room))).first():
            raise OrgError('WORKSPACE_ASSOCIATION_REQUIRED', 409)

    def _plaintext(self, token, room, channel):
        if ('m.room.encryption', '') in self.lifecycle._events(token, channel):
            raise OrgError('TASK_SCOPE', 409)

    def _created(self, conn, room, channel, snapshot):
        """Optional content audience binding; legacy authorization is unchanged."""

    def _scope(self, table, room, channel=None):
        result = (table.c.namespace == self.service.namespace,
                  table.c.server_name == self.verifier.server_name, table.c.room_id == room)
        return result + ((table.c.channel == channel,) if channel is not None else ())

    def _snapshot(self, token, room, channel):
        actor = self.verifier.verify(token, room)
        self.verifier.identity(token, channel)
        return self._snapshot_from_observation(token, room, channel, actor)

    def _snapshot_from_observation(self, token, room, channel, actor):
        if channel == room:
            raise OrgError('TASK_SCOPE', 409)
        parent = self.lifecycle._events(token, room)
        child = self.lifecycle._events(token, channel)
        creation = child.get(('m.room.create', ''), {}).get('content', {})
        link = parent.get(('m.space.child', channel), {})
        if (creation.get('room_version') != '11' or creation.get('type') == 'm.space' or
                creation.get('co.guduu.organization') != room or not link.get('content', {}).get('via') or
                any(kind == 'm.space.parent' and key != room and event['content'].get('via')
                    for (kind, key), event in child.items())):
            raise OrgError('TASK_SCOPE', 409)
        joined = self.verifier.transport('/joined_rooms', token)
        if not isinstance(joined, dict) or not isinstance(joined.get('joined_rooms'), list):
            raise OrgError('WORKSPACE_UNAVAILABLE', 503)
        if channel not in joined['joined_rooms']:
            raise OrgError('FORBIDDEN', 403)
        members = {}
        for (kind, mxid), event in child.items():
            if kind != 'm.room.member' or event['content'].get('membership') != 'join':
                continue
            address = self.verifier.address(mxid)
            organization_member = parent.get(('m.room.member', mxid), {})
            if not address or organization_member.get('content', {}).get('membership') != 'join':
                continue
            ids = [event.get('event_id'), organization_member.get('event_id')]
            if not all(isinstance(item, str) and item for item in ids):
                raise OrgError('WORKSPACE_UNAVAILABLE', 503)
            # Display names are only presentation, never identity or authorization.
            name = event['content'].get('displayname')
            members[address] = {'bindings': ids, 'name': name[:120] if isinstance(name, str) else address}
        if actor['address'] not in members:
            raise OrgError('FORBIDDEN', 403)
        joined_organization = [mxid for (kind, mxid), event in parent.items()
                               if kind == 'm.room.member' and event.get('content', {}).get('membership') == 'join']
        self_review_allowed = (actor['manager'] and len(joined_organization) == 1 and
                               self.verifier.address(joined_organization[0]) == actor['address'])
        return {'actor': actor['address'], 'manager': actor['manager'], 'members': members,
                'self_review_allowed': self_review_allowed,
                'fingerprint': actor['fingerprint'], 'link': link.get('event_id')}

    def _row(self, conn, room, channel):
        return conn.execute(select(self.table_map.get(tasks, tasks)).where(*self._scope(self.table_map.get(tasks, tasks), room, channel))).mappings().first()

    def _reviewer_valid(self, snapshot, definition):
        return (not self.require_independent_reviewer or definition['owner'] != definition['reviewer'] or
                (snapshot.get('self_review_allowed') is True and definition['owner'] == snapshot['actor']))

    def _allowed(self, snapshot, row):
        if row is None:
            return ['create'] if snapshot['manager'] else []
        definition, bindings = json.loads(row['definition']), json.loads(row['bindings'])
        actor = snapshot['actor']
        def assigned(role):
            return (definition[role] == actor and
                    snapshot['members'][actor]['bindings'] == bindings[role])
        result = []
        for action, (sources, _) in TRANSITIONS.items():
            if not self._reviewer_valid(snapshot, definition) and action not in {'cancel', 'archive'}:
                continue
            if action == 'confirm_plan' and definition.get('work_plan', {}).get('status') != 'draft':
                continue
            if action == 'clarify' and definition.get('work_plan'):
                continue
            if row['status'] not in sources:
                continue
            if action in {'approve', 'reject'}:
                permitted = assigned('reviewer')
            elif action in {'archive', 'reopen'}:
                permitted = snapshot['manager']
            elif action == 'cancel':
                permitted = assigned('owner') or snapshot['manager']
            else:
                permitted = assigned('owner')
            if permitted:
                result.append(action)
        return result

    def require_confirmed_plan(self, conn, snapshot, row, revision, plan_version):
        if not row or row['revision'] != revision:
            raise OrgError('TASK_CONFLICT', 409)
        if row['status'] not in {'draft', 'in_progress'}:
            raise OrgError('TASK_PLAN_STATE', 409)
        definition, bindings = json.loads(row['definition']), json.loads(row['bindings'])
        if not self._reviewer_valid(snapshot, definition):
            raise OrgError('TASK_INDEPENDENT_REVIEWER', 409)
        plan = definition.get('work_plan')
        if snapshot['actor'] != definition['owner']:
            raise OrgError('FORBIDDEN', 403)
        if (not plan or plan['version'] != plan_version or plan['status'] != 'confirmed' or
                plan.get('confirmed_by') != definition['owner'] or
                plan.get('binding_digest') != plan_versions.digest(definition, bindings, plan)):
            raise OrgError('TASK_PLAN_CONFIRMATION_REQUIRED', 409)
        if any(snapshot['members'].get(definition[role], {}).get('bindings') != bindings[role]
               for role in ('owner', 'reviewer')):
            raise OrgError('TASK_MEMBER_REQUIRED', 409)
        return plan

    def _guard(self, conn, room, channel):
        self.lifecycle._archive_guard(conn, room)
        if conn.execute(select(workspace_exit.c.subject).where(*self._scope(workspace_exit, room),
                workspace_exit.c.status == 'executing')).first():
            raise OrgError('EXIT_PENDING', 409)
        archive = conn.execute(select(workspace_channel_archive.c.status).where(
            *self._scope(workspace_channel_archive, room, channel))).scalar_one_or_none()
        if archive == 'archived':
            raise OrgError('TASK_CHANNEL_ARCHIVED', 409)

    def _response(self, conn, room, channel, snapshot):
        row = self._row(conn, room, channel)
        history = conn.execute(select(self.table_map.get(events, events)).where(*self._scope(self.table_map.get(events, events), room, channel))
                               .order_by(self.table_map.get(events, events).c.sequence.desc()).limit(51)).mappings().all()
        allowed = self._allowed(snapshot, row)
        blocked = None
        try:
            self._guard(conn, room, channel)
        except OrgError as exc:
            allowed, blocked = [], exc.code
        return {'room_id': room, 'channel': channel, 'runner_status': 'not_connected',
                'task': None if row is None else {**{key: row[key] for key in ('revision', 'status', 'delivery', 'updated_at')},
                                                **json.loads(row['definition'])},
                'allowed_actions': allowed, 'blocked_reason': blocked,
                'members': [{'address': key, 'name': value['name']} for key, value in sorted(snapshot['members'].items())],
                'history': [{key: entry[key] for key in ('actor', 'action', 'status', 'note', 'revision', 'created_at', 'sequence')}
                            for entry in reversed(history[:50])], 'history_truncated': len(history) > 50}

    def read(self, token, room, channel):
        try:
            before = self._snapshot(token, room, channel)
            with self.service.engine.connect() as conn:
                self._associated(conn, room)
                result = self._response(conn, room, channel, before)
                if self._snapshot(token, room, channel) != before:
                    raise OrgError('TASK_CHANGED', 409)
                return result
        except SQLAlchemyError:
            raise OrgError('TASK_UNAVAILABLE', 503) from None

    def change(self, token, room, channel, action, revision, request_id, payload):
        if (not isinstance(action, str) or action not in {'create', *TRANSITIONS} or
                not isinstance(revision, str) or not re.fullmatch(r'(?:[0-9a-f]{32})?', revision) or
                not isinstance(request_id, str) or not re.fullmatch(r'[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}', request_id) or
                type(payload) is not dict):
            raise OrgError('INVALID_REQUEST')
        if action == 'create':
            if set(payload) != {'goal', 'acceptance', 'owner', 'reviewer'}:
                raise OrgError('INVALID_REQUEST')
            payload = {key: text(value, 44 if key in {'owner', 'reviewer'} else 2000) for key, value in payload.items()}
            note = ''
        elif action == 'edit_plan':
            if set(payload) not in ({'plan'}, {'plan', 'goal', 'acceptance'}):
                raise OrgError('INVALID_REQUEST')
            criteria = {k: text(payload[k], 2000) for k in ('goal', 'acceptance')} if 'goal' in payload else {}
            payload = {'plan': plan_versions.validate(payload['plan'], text), **criteria}
            note = ''
        elif action == 'confirm_plan':
            if (set(payload) != {'plan_version'} or type(payload['plan_version']) is not str or
                    not re.fullmatch('[a-f0-9]{32}', payload['plan_version'])):
                raise OrgError('INVALID_REQUEST')
            note = ''
        else:
            if set(payload) != {'note'}:
                raise OrgError('INVALID_REQUEST')
            note = text(payload['note'], 4000, action in {'submit', 'block', 'reject', 'cancel', 'reopen', 'clarify'})
            payload = {'note': note}
        digest = hashlib.sha256(json.dumps([action, revision, payload], sort_keys=True).encode()).hexdigest()
        try:
            before = self._snapshot(token, room, channel)
            if action == 'create' and not self._reviewer_valid(before, payload):
                raise OrgError('TASK_INDEPENDENT_REVIEWER', 409)
            with self.service.engine.begin() as conn:
                self.lifecycle._lock(conn, room)
                if self._snapshot(token, room, channel) != before:
                    raise OrgError('TASK_CHANGED', 409)
                previous = conn.execute(select(self.table_map.get(events, events)).where(*self._scope(self.table_map.get(events, events), room, channel),
                                                              self.table_map.get(events, events).c.request_id == request_id)).mappings().first()
                if previous:
                    if previous['request_hash'] != digest or previous['actor'] != before['actor']:
                        raise OrgError('TASK_REQUEST_CONFLICT', 409)
                    return self._response(conn, room, channel, before)
                self._guard(conn, room, channel)
                row = self._row(conn, room, channel)
                if revision != (row['revision'] if row else ''):
                    raise OrgError('TASK_CONFLICT', 409)
                if action not in self._allowed(before, row):
                    raise OrgError('FORBIDDEN', 403)
                if action == 'create':
                    if any(payload[role] not in before['members'] for role in ('owner', 'reviewer')):
                        raise OrgError('TASK_MEMBER_REQUIRED', 409)
                    values = {'definition': json.dumps(payload), 'bindings': json.dumps({
                        role: before['members'][payload[role]]['bindings'] for role in ('owner', 'reviewer')}),
                        'status': 'draft', 'delivery': ''}
                else:
                    values = {'status': TRANSITIONS[action][1]}
                    if action in {'edit_plan', 'confirm_plan'}:
                        definition, bindings = json.loads(row['definition']), json.loads(row['bindings'])
                        if any(before['members'].get(definition[role], {}).get('bindings') != bindings[role]
                               for role in ('owner', 'reviewer')):
                            raise OrgError('TASK_MEMBER_REQUIRED', 409)
                        current = definition.get('work_plan')
                        if action == 'edit_plan':
                            history = definition.get('plan_history', [])
                            if len(history) >= 19:
                                raise OrgError('TASK_PLAN_VERSION_LIMIT', 409)
                            if current:
                                prior = current
                                if 'goal' in payload and any(payload[k] != definition[k] for k in ('goal', 'acceptance')):
                                    prior = {**current, 'goal': definition['goal'], 'acceptance': definition['acceptance']}
                                definition['plan_history'] = [*history, prior]
                            if 'goal' in payload:
                                definition.update(goal=payload['goal'], acceptance=payload['acceptance'])
                            current = {**payload['plan'], 'version': uuid.uuid4().hex,
                                'number': current['number'] + 1 if current else 1,
                                'source_revision': current['source_revision'] if current else revision,
                                'status': 'draft'}
                        else:
                            if not current or current['version'] != payload['plan_version']:
                                raise OrgError('TASK_CONFLICT', 409)
                            if current['questions']:
                                raise OrgError('TASK_PLAN_QUESTIONS', 409)
                            current = {**current, 'status': 'confirmed', 'confirmed_by': before['actor'],
                                'confirmed_at': int(self.service.clock()),
                                'binding_digest': plan_versions.digest(definition, bindings, current)}
                        definition['work_plan'] = current
                        values['definition'] = json.dumps(definition)
                    if action == 'start':
                        definition = json.loads(row['definition'])
                        current = definition.get('work_plan')
                        if current or definition.get('conversation') or conn.execute(select(self.table_map.get(plans, plans).c.status).where(*self._scope(self.table_map.get(plans, plans), room, channel),
                                self.table_map.get(plans, plans).c.revision == revision)).first():
                            self.require_confirmed_plan(conn, before, row, revision,
                                current['version'] if current else '')
                    if action == 'clarify':
                        definition, bindings = json.loads(row['definition']), json.loads(row['bindings'])
                        if any(before['members'].get(definition[role], {}).get('bindings') != bindings[role]
                               for role in ('owner', 'reviewer')):
                            raise OrgError('TASK_MEMBER_REQUIRED', 409)
                        plan = conn.execute(select(self.table_map.get(plans, plans)).where(*self._scope(self.table_map.get(plans, plans), room, channel),
                            self.table_map.get(plans, plans).c.revision == revision)).mappings().first()
                        if not plan or plan['status'] != 'succeeded':
                            raise OrgError('TASK_CLARIFICATION_PLAN_REQUIRED', 409)
                        response = json.loads(plan['plan'])
                        conversation = definition.get('conversation', [])
                        if len(conversation) >= 8:
                            raise OrgError('TASK_CONTEXT_LIMIT', 409)
                        # Bound the complete model input to the existing planning contract.
                        context = [*conversation, {'summary': response['summary'],
                            'questions': response['questions'], 'answer': note}]
                        initial_goal = definition.get('initial_goal', definition['goal'])
                        history = json.dumps([{'previous_ai_questions': turn['questions'],
                            'owner_reply': turn['answer']} for turn in context], ensure_ascii=False)
                        goal = (initial_goal + '\n\nTask clarification history: these are previous questions and '
                            'the task owner answers. Apply the answers to the plan; ask only remaining unresolved '
                            'questions. Do not repeat answered questions.\n' + history)
                        if len(goal.encode('utf-16-le')) > 4000:
                            raise OrgError('TASK_CONTEXT_LIMIT', 409)
                        definition.setdefault('initial_goal', definition['goal'])
                        definition.update(goal=goal, conversation=context)
                        values['definition'] = json.dumps(definition)

                    if action == 'submit':
                        values['delivery'] = note
                    if action == 'reopen':
                        # Reopening cannot silently restore duties revoked by leaving/rejoining.
                        definition, bindings = json.loads(row['definition']), json.loads(row['bindings'])
                        if any(before['members'].get(definition[role], {}).get('bindings') != bindings[role]
                               for role in ('owner', 'reviewer')):
                            raise OrgError('TASK_MEMBER_REQUIRED', 409)
                        values['delivery'] = ''
                        if definition.get('work_plan'):
                            old_plan = definition['work_plan']
                            definition['work_plan'] = {k: v for k, v in old_plan.items()
                                if k not in {'confirmed_by', 'confirmed_at', 'binding_digest'}}
                            definition['work_plan']['status'] = 'draft'
                            values['definition'] = json.dumps(definition)
                values.update(revision=uuid.uuid4().hex, updated_at=int(self.service.clock()))
                if action in {'clarify', 'edit_plan', 'confirm_plan', 'start'}:
                    choice = conn.execute(select(self.table_map.get(choices, choices)).where(*self._scope(self.table_map.get(choices, choices), room, channel),
                        self.table_map.get(choices, choices).c.revision == revision)).mappings().first()
                    if choice:
                        conn.execute(insert(self.table_map.get(choices, choices)).values(**{**dict(choice), 'revision': values['revision'],
                            'choice_revision': uuid.uuid4().hex}))
                if row:
                    document_choice = conn.execute(select(self.table_map.get(document_choices, document_choices)).where(*self._scope(self.table_map.get(document_choices, document_choices), room, channel),
                        self.table_map.get(document_choices, document_choices).c.revision == revision)).mappings().first()
                    if document_choice:
                        conn.execute(insert(self.table_map.get(document_choices, document_choices)).values(**{**dict(document_choice), 'revision': values['revision'],
                            'choice_revision': uuid.uuid4().hex}))
                    if conn.execute(update(self.table_map.get(tasks, tasks)).where(*self._scope(self.table_map.get(tasks, tasks), room, channel), self.table_map.get(tasks, tasks).c.revision == revision)
                                    .values(**values)).rowcount != 1:
                        raise OrgError('TASK_CONFLICT', 409)
                else:
                    conn.execute(insert(self.table_map.get(tasks, tasks)).values(namespace=self.service.namespace, server_name=self.verifier.server_name,
                                                      room_id=room, channel=channel, **values))
                    self._created(conn, room, channel, before)
                sequence = (conn.scalar(select(func.max(self.table_map.get(events, events).c.sequence)).where(*self._scope(self.table_map.get(events, events), room, channel))) or 0) + 1
                conn.execute(insert(self.table_map.get(events, events)).values(namespace=self.service.namespace, server_name=self.verifier.server_name,
                    room_id=room, channel=channel, request_id=request_id, request_hash=digest, actor=before['actor'],
                    action=action, status=values['status'], note=note, revision=values['revision'],
                    created_at=values['updated_at'], sequence=sequence))
                from .task_notifications import record
                record(self, conn, room, channel, self._row(conn, room, channel), action, request_id, values['updated_at'])
                result = self._response(conn, room, channel, before)
                if self._snapshot(token, room, channel) != before:
                    raise OrgError('TASK_CHANGED', 409)
                return result
        except SQLAlchemyError:
            raise OrgError('TASK_UNAVAILABLE', 503) from None
