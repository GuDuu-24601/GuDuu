# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Execute approved Main AI escalations under the caller's live session.

Reads run directly: a verified cross-channel read and host-registered read
executors (connector checks). The one brokered write, ``channel.manage``
(rename or topic), runs only with a sealed confirmation bound to the exact
change and the room state it was shown against; it is single use, and an
unconfirmable Matrix result is recorded as ``uncertain`` and reconciled by
reading room state, never replayed. Other writes (sending mail) answer
``unavailable``. L3 work never executes here. Read failures are not retried.
"""
import json
from urllib.error import HTTPError
from urllib.parse import quote
from urllib.request import ProxyHandler, Request, build_opener
from sqlalchemy import select, update

from .channel_ai_schema import turns
from .main_ai_control_schema import escalations
from .main_ai_escalations import ID, canonical
from .service import OrgError
from .workspace import NoRedirect

BROKERABLE_STATES = {'approved_once', 'approved_channel'}
MANAGE_FIELDS = {'set_name': ('m.room.name', 'name'), 'set_topic': ('m.room.topic', 'topic')}
STALE_EXECUTION = 120


class StateWriteUncertain(Exception):
    """The homeserver may or may not have applied the write."""


def matrix_state_writer(verifier):
    """PUT one state event; only a homeserver 4xx counts as definitely not applied."""
    def write(token, room, kind, content):
        request = Request(verifier.base_url + '/_matrix/client/v3/rooms/' + quote(room, safe='') + '/state/'
                          + quote(kind, safe=''), data=json.dumps(content).encode(), method='PUT',
                          headers={'Authorization': 'Bearer ' + token, 'Content-Type': 'application/json'})
        try:
            with build_opener(ProxyHandler({}), NoRedirect()).open(request, timeout=10) as response:
                raw = response.read(65537)
        except HTTPError as exc:
            if exc.code < 500:
                raise OrgError('LOGIN_REQUIRED' if exc.code == 401 else 'CHANNEL_MANAGE_REJECTED',
                               401 if exc.code == 401 else 409) from None
            raise StateWriteUncertain() from None
        except Exception:
            raise StateWriteUncertain() from None
        try:
            event_id = json.loads(raw).get('event_id')
        except (ValueError, AttributeError):
            event_id = None
        return event_id if isinstance(event_id, str) else None
    return write


def _room(value):
    return isinstance(value, str) and value.startswith('!') and len(value) <= 255


class MainAIBroker:
    def __init__(self, service):
        self.service = service
        self.c = service.conversation
        self.engine = self.c.engine
        self.authority = self.c.authority
        self.executors = {}
        self.state_writer = None

    def register_executor(self, capability, fn):
        self.executors[capability] = fn

    def execute(self, token, room, escalation_id, *, channel=None, params=None, confirmation=None):
        escalator = getattr(self.service, 'escalations', None)
        if escalator is None or not escalator.available():
            raise OrgError('AUTHORITY_UNAVAILABLE', 503)
        if not isinstance(escalation_id, str) or not ID.fullmatch(escalation_id):
            raise OrgError('INVALID_REQUEST')
        if params is not None and type(params) is not dict:
            raise OrgError('INVALID_REQUEST')
        clean_params = params or {}
        ch = channel if channel is not None else room
        snap = escalator.channel_snapshot(token, room, ch, write=True)
        with self.engine.connect() as conn:
            row, doc = escalator._locked_escalation(conn, room, ch, snap, escalation_id)
            policy = escalator.read_policy(conn, snap['actor'])
        state, capability, tier = row['state'], row['capability'], doc.get('tier', 'L2')
        if tier == 'L3' or doc.get('isolated_worktree'):
            raise OrgError('L3_REQUIRES_TERMINAL', 400)

        if capability == 'channel.manage':
            return self._channel_manage(escalator, token, room, ch, snap, row, doc, clean_params, confirmation)
        if confirmation is not None:
            raise OrgError('INVALID_REQUEST')
        executor = self.executors.get(capability)
        if executor is None and capability != 'channel.cross_read':
            return dict(status='unavailable', capability=capability, escalation_id=escalation_id,
                        message=f'Capability {capability} has no live executor on this node. '
                                'It stays unavailable; nothing was executed.')

        if state == 'pending_main_ai' and tier == 'L1':
            # The user pressed execute; L1 reads may skip a separate approval only by policy.
            if not policy['auto_broker_l1']:
                raise OrgError('HUMAN_APPROVAL_REQUIRED', 409)
            escalator.resolve(token, room, escalation_id, 'approve_once', channel=ch,
                              note='Auto-brokered under L1 policy.', expected_state={'pending_main_ai'})
        elif state not in BROKERABLE_STATES:
            raise OrgError('TASK_CHANGED', 409)

        if executor is not None:
            outcome = executor(token=token, room=room, channel=ch,
                               escalation=dict(id=escalation_id, capability=capability, tier=tier),
                               params=clean_params)
            summary = str(outcome.get('summary') or '').strip()[:3900]
            note = str(outcome.get('note') or 'Executed by Main AI broker.')[:1000]
        else:
            summary = self._cross_read(token, clean_params)
            note = 'Cross-channel read brokered by Main AI.'
        if not summary:
            raise OrgError('BROKER_EMPTY_RESULT', 502)
        completed = escalator.resolve(token, room, escalation_id, 'complete', channel=ch, result_summary=summary,
                                      note=note, expected_state=BROKERABLE_STATES)
        return dict(status='executed', escalation=completed, summary=summary)

    def _cross_read(self, token, params):
        target_room = params.get('target_room')
        target_channel = params.get('target_channel') or target_room
        if set(params) - {'target_room', 'target_channel'} or not _room(target_room) or not _room(target_channel):
            raise OrgError('INVALID_REQUEST')
        # Live read access to the target is rechecked; history follows its audiences.
        snap = self.authority.snapshot(token, target_room, target_channel, write=False)
        with self.engine.connect() as conn:
            rows = conn.execute(select(turns).where(*self.c.where(turns, target_room, target_channel))
                                .order_by(turns.c.sequence.desc()).limit(5)).mappings().all()
        snippets = []
        for row in reversed(rows):
            try:
                audience = json.loads(row['audience'])
            except (TypeError, ValueError):
                continue
            if not isinstance(audience, dict) or not self.authority.visible(snap, audience):
                continue
            data = self.c.open(row)
            text = str(data.get('text') or '').strip()
            result = data.get('result') if row['status'] == 'succeeded' else None
            reply = str((result or {}).get('reply') or '').strip() if isinstance(result, dict) else ''
            if text:
                snippets.append(f"#{row['sequence']}: {text[:180]}" + (f' -> {reply[:180]}' if reply else ''))
        if self.authority.snapshot(token, target_room, target_channel, write=False) != snap:
            raise OrgError('TASK_CHANGED', 409)
        if not snippets:
            return f'Cross-channel read of {target_channel}: verified access, no recorded AI turns yet.'
        return f'Cross-channel read of {target_channel} ({len(snippets)} recent turn(s)):\n' + '\n'.join(snippets)

    # ---- channel.manage: confirmed, single-use, reconciled write ----

    def _state(self, token, ch, kind, key):
        events = self.c.tasks.lifecycle._events(token, ch)
        event = events.get((kind, ''), {})
        value = event.get('content', {}).get(key, '')
        return (value if isinstance(value, str) else ''), event.get('event_id') or ''

    def _transition(self, escalator, token, room, ch, escalation_id, expected, mutate):
        """Re-read the escalation under the channel lock and apply ``mutate``."""
        snap = escalator.channel_snapshot(token, room, ch, write=True)
        now = int(self.c.clock())
        with self.engine.begin() as conn:
            self.c.lock(conn, room, ch)
            row, doc = escalator._locked_escalation(conn, room, ch, snap, escalation_id)
            if row['state'] not in expected:
                raise OrgError('TASK_CHANGED', 409)
            state = mutate(row, doc, now)
            updated = dict(row, state=state, updated_at=now)
            conn.execute(update(escalations).where(
                *self.c.where(escalations, room, ch), escalations.c.id == escalation_id,
                escalations.c.state == row['state']).values(state=state, updated_at=now,
                                                            document=self.c.seal(updated, doc)))
            return escalator._project(updated, doc)

    def _channel_manage(self, escalator, token, room, ch, snap, row, doc, params, confirmation):
        escalation_id = row['id']
        if row['state'] in ('executing', 'uncertain'):
            return self._reconcile(escalator, token, room, ch, row, doc)
        if row['state'] not in BROKERABLE_STATES:
            raise OrgError('TASK_CHANGED', 409)
        operation, value = params.get('operation'), params.get('value')
        if (set(params) != {'operation', 'value'} or operation not in MANAGE_FIELDS or not isinstance(value, str)
                or not value.strip() or len(value.strip()) > 300 or '\x00' in value):
            raise OrgError('INVALID_REQUEST')
        value = value.strip()
        kind, key = MANAGE_FIELDS[operation]
        current, event_id = self._state(token, ch, kind, key)
        # The revision covers the edited event and the caller's manager/power-level fingerprint.
        revision = canonical([event_id, snap['fingerprint']])
        content = dict(actor=snap['actor'], escalation_id=escalation_id, room_id=room, channel=ch,
                       operation=operation, value=value, state_revision=revision)
        now = int(self.c.clock())
        if confirmation is None:
            token_value, expires_at = escalator.confirmations.issue('channel-manage', content, now)
            return dict(status='awaiting_confirmation', capability='channel.manage', escalation_id=escalation_id,
                        change=dict(room_id=room, channel=ch, operation=operation, field=key, current=current,
                                    proposed=value),
                        state_revision=escalator.confirmations.digest(revision), confirmation=token_value,
                        expires_at=expires_at)
        escalator.confirmations.check('channel-manage', confirmation, content, now)
        digest = escalator.confirmations.digest(confirmation)

        def start(live, live_doc, at):
            if any(w.get('confirmation') == digest for w in live_doc.get('writes', [])):
                raise OrgError('ALREADY_SUBMITTED', 409)
            live_doc['writes'] = (live_doc.get('writes', []) + [dict(
                confirmation=digest, kind=kind, key=key, value=value, previous=current, previous_event=event_id,
                prior_state=live['state'], started_at=at, result='executing')])[-10:]
            return 'executing'
        self._transition(escalator, token, room, ch, escalation_id, BROKERABLE_STATES, start)
        writer = self.state_writer or matrix_state_writer(self.authority.verifier)
        try:
            new_event = writer(token, ch, kind, {key: value})
        except StateWriteUncertain:
            view = self._transition(escalator, token, room, ch, escalation_id, {'executing'},
                                    lambda r, d, at: self._mark(d, digest, 'uncertain') or 'uncertain')
            return dict(status='uncertain', escalation=view,
                        message='The channel change could not be confirmed. It will not be retried; '
                                'execute again to check the channel state.')
        except OrgError:
            # Definitively rejected by the homeserver: nothing applied, approval stays usable.
            self._transition(escalator, token, room, ch, escalation_id, {'executing'},
                             lambda r, d, at: self._mark(d, digest, 'rejected') or d['writes'][-1]['prior_state'])
            raise
        summary = f'Updated channel {ch} {key} to: {value}'
        view = self._transition(escalator, token, room, ch, escalation_id, {'executing'},
                                lambda r, d, at: self._finish(d, digest, summary, new_event))
        return dict(status='executed', escalation=view, summary=summary)

    @staticmethod
    def _mark(doc, digest, result):
        for write in doc.get('writes', []):
            if write.get('confirmation') == digest:
                write['result'] = result

    def _finish(self, doc, digest, summary, event_id=None):
        self._mark(doc, digest, 'applied')
        if event_id:
            doc['writes'][-1]['event_id'] = event_id
        doc['result_summary'] = summary
        return 'completed'

    def _reconcile(self, escalator, token, room, ch, row, doc):
        """Settle an unconfirmed write by reading room state; never send it again."""
        write = (doc.get('writes') or [None])[-1]
        if not write:
            raise OrgError('TASK_CHANGED', 409)
        if row['state'] == 'executing' and int(self.c.clock()) - write['started_at'] < STALE_EXECUTION:
            raise OrgError('BROKER_IN_PROGRESS', 409)
        current, event_id = self._state(token, ch, write['kind'], write['key'])
        state = row['state']
        if current == write['value']:
            summary = f"Verified channel {ch} {write['key']} is: {write['value']}"
            view = self._transition(escalator, token, room, ch, row['id'], {state},
                                    lambda r, d, at: self._finish(d, write['confirmation'], summary))
            return dict(status='executed', escalation=view, summary=summary)
        if event_id == write['previous_event']:
            # Room state is unchanged since the confirmation: the write was not applied.
            view = self._transition(escalator, token, room, ch, row['id'], {state},
                                    lambda r, d, at: self._mark(d, write['confirmation'], 'not_applied')
                                    or write['prior_state'])
            return dict(status='not_applied', escalation=view,
                        message='The channel change was not applied. Confirm it again to retry.')
        view = self._transition(escalator, token, room, ch, row['id'], {state},
                                lambda r, d, at: self._mark(d, write['confirmation'], 'uncertain') or 'uncertain')
        return dict(status='uncertain', escalation=view,
                    message='The channel changed in another way since this request. Check it before deciding.')

