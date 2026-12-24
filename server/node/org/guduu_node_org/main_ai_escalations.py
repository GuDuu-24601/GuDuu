# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Durable encrypted Main AI escalations, channel capability grants and policy.

Every read and write rechecks the caller's live channel snapshot. Rows are
bound to the actor and the membership fingerprint, so a changed membership,
another account or another node never sees or resolves an escalation. A grant
or decision only records consent; nothing here performs an external action.
"""
import base64
import hashlib
import json
import os
import re
import uuid
from sqlalchemy import inspect, insert, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

from . import main_ai_authority as authority_policy
from .main_ai_control_schema import authority_policies, capability_grants, escalations
from .service import OrgError

PENDING_STATES = {'pending_main_ai', 'pending_human'}
ACTIVE_STATES = PENDING_STATES | {'approved_once', 'approved_channel', 'dispatched_terminal'}
DECISIONS = {'approve_once', 'approve_channel', 'escalate_human', 'dispatch_terminal', 'complete', 'deny', 'cancel'}
ID = re.compile('[a-f0-9]{32}')


def clean_text(value, limit):
    if value is None:
        return ''
    if not isinstance(value, str) or len(value) > limit or '\x00' in value:
        raise OrgError('INVALID_REQUEST')
    return value.strip()


def upsert(conn):
    return pg_insert if conn.dialect.name == 'postgresql' else sqlite_insert


class SealedRows:
    """AES-GCM documents bound to a purpose label and identifying columns."""

    def __init__(self, cipher):
        self.cipher = cipher

    def seal(self, aad, data):
        nonce = os.urandom(12)
        aad = json.dumps(aad, separators=(',', ':')).encode()
        return base64.b64encode(nonce + self.cipher.encrypt(nonce, json.dumps(data, ensure_ascii=False).encode(), aad)).decode()

    def open(self, aad, blob):
        raw = base64.b64decode(blob)
        aad = json.dumps(aad, separators=(',', ':')).encode()
        return json.loads(self.cipher.decrypt(raw[:12], raw[12:], aad))


CONFIRMATION_TTL = 600


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=False)


class Confirmations:
    """Sealed, expiring confirmations bound to an account and exact content.

    The token proves this node showed that content to that account recently;
    single use is enforced by the caller recording ``digest(token)``.
    """

    def __init__(self, cipher, namespace, server_name):
        self.sealed = SealedRows(cipher)
        self.aad = lambda purpose: ['main-ai-confirm-v1', purpose, namespace, server_name]

    def issue(self, purpose, content, now):
        expires_at = now + CONFIRMATION_TTL
        return self.sealed.seal(self.aad(purpose), dict(content=content, expires_at=expires_at)), expires_at

    def check(self, purpose, token, content, now):
        if not isinstance(token, str) or not token or len(token) > 8000:
            raise OrgError('CONFIRMATION_REQUIRED', 409)
        try:
            opened = self.sealed.open(self.aad(purpose), token)
        except Exception:
            raise OrgError('CONFIRMATION_REQUIRED', 409) from None
        if (type(opened.get('expires_at')) is not int or opened['expires_at'] < now
                or canonical(opened.get('content')) != canonical(content)):
            raise OrgError('CONFIRMATION_REQUIRED', 409)

    @staticmethod
    def digest(token):
        return hashlib.sha256(token.encode()).hexdigest()


class ControlBase:
    """Shared live-membership and actor resolution for Main AI control services."""

    def __init__(self, service):
        self.service = service
        self.c = service.conversation
        self.engine = self.c.engine
        self.authority = self.c.authority
        self.verifier = self.authority.verifier
        self.sealed = SealedRows(self.c.cipher)

    @property
    def confirmations(self):
        return Confirmations(self.c.cipher, self.namespace, self.verifier.server_name)

    @property
    def namespace(self):
        return self.c.tasks.service.namespace

    def actor(self, token):
        # Account identity only; never trust an actor named by the client.
        return self.verifier.account(token)

    def channel_snapshot(self, token, room, channel=None, *, write=False):
        ch = channel if channel is not None else room
        if (not isinstance(room, str) or not room.startswith('!') or len(room) > 255
                or not isinstance(ch, str) or not ch.startswith('!') or len(ch) > 255):
            raise OrgError('INVALID_REQUEST')
        snap = self.authority.snapshot(token, room, ch, write=write)
        if write and not snap.get('manager'):
            raise OrgError('FORBIDDEN', 403)
        return snap

    def live_snapshots(self, token, *, write=False):
        """Memoized per-request membership checks for cross-channel system views."""
        cache = {}

        def snap(room, channel):
            if (room, channel) not in cache:
                try:
                    cache[(room, channel)] = self.authority.snapshot(token, room, channel, write=write)
                except OrgError:
                    cache[(room, channel)] = None
            return cache[(room, channel)]
        return snap


class MainAIEscalations(ControlBase):
    def available(self):
        insp = inspect(self.engine)
        return all(insp.has_table(t.name) for t in (escalations, capability_grants, authority_policies))

    def ensure_available(self):
        if not self.available():
            raise OrgError('AUTHORITY_UNAVAILABLE', 503)

    # ---- Policy (account scoped) ----

    def _policy_aad(self, actor):
        return ['main-ai-policy-v1', self.namespace, self.verifier.server_name, actor]

    def read_policy(self, conn, actor):
        if not inspect(conn).has_table(authority_policies.name):
            return authority_policy.default_policy()
        row = conn.execute(select(authority_policies).where(
            authority_policies.c.namespace == self.namespace,
            authority_policies.c.server_name == self.verifier.server_name,
            authority_policies.c.actor == actor)).mappings().first()
        if not row:
            return authority_policy.default_policy()
        return authority_policy.normalize_policy(self.sealed.open(self._policy_aad(actor), row['document']))

    def update_policy(self, token, updates):
        self.ensure_available()
        if type(updates) is not dict or not updates or set(updates) - set(authority_policy.POLICY_KEYS):
            raise OrgError('INVALID_REQUEST')
        actor = self.actor(token)
        now = int(self.c.clock())
        with self.engine.begin() as conn:
            try:
                normalized = authority_policy.normalize_policy({**self.read_policy(conn, actor), **updates})
            except ValueError:
                raise OrgError('INVALID_REQUEST') from None
            sealed = self.sealed.seal(self._policy_aad(actor), normalized)
            conn.execute(upsert(conn)(authority_policies).values(
                namespace=self.namespace, server_name=self.verifier.server_name, actor=actor,
                updated_at=now, document=sealed).on_conflict_do_update(
                index_elements=['namespace', 'server_name', 'actor'], set_={'updated_at': now, 'document': sealed}))
        return normalized

    # ---- Grants ----

    @staticmethod
    def _grant_aad(row):
        return ['main-ai-grant-v1', row['namespace'], row['server_name'], row['room_id'], row['channel'],
                row['capability'], row['actor']]

    @staticmethod
    def _project_grant(row, doc):
        return dict(capability=row['capability'], room_id=row['room_id'], channel=row['channel'], state=row['state'],
                    tier=doc.get('tier', 'L2'), scope=doc.get('scope', 'channel'),
                    granted_at=doc.get('granted_at', row['updated_at']), updated_at=row['updated_at'],
                    escalation_id=doc.get('escalation_id'), note=doc.get('note', ''))

    def active_grants(self, conn, room, snap, channel):
        rows = conn.execute(select(capability_grants).where(
            *self.c.where(capability_grants, room, channel),
            capability_grants.c.actor == snap['actor'],
            capability_grants.c.binding == snap['fingerprint'],
            capability_grants.c.state == 'active').order_by(capability_grants.c.capability)).mappings().all()
        audience = self.authority.audience(snap)
        items = []
        for row in rows:
            doc = self.sealed.open(self._grant_aad(row), row['document'])
            if doc.get('audience') == audience:
                items.append(self._project_grant(row, doc))
        return items

    # ---- Escalations ----

    @staticmethod
    def _project(row, doc):
        return dict(id=row['id'], room_id=row['room_id'], channel=row['channel'], capability=row['capability'],
                    tier=doc['tier'], request_kind=doc['request_kind'], scope=doc['scope'], state=row['state'],
                    reason=doc['reason'], proposed_action=doc.get('proposed_action', ''),
                    recommended_path=doc.get('recommended_path', 'grant'),
                    isolated_worktree=bool(doc.get('isolated_worktree', False)), source=doc.get('source', 'human'),
                    personal=bool(doc.get('personal', row['room_id'] == row['channel'])),
                    multi_member=bool(doc.get('multi_member', False)), task_id=None, note=doc.get('note', ''),
                    terminal_slot=doc.get('terminal_slot'), terminal_brief=doc.get('terminal_brief'),
                    result_summary=doc.get('result_summary', ''), created_at=row['created_at'],
                    updated_at=row['updated_at'])

    def read_channel(self, token, room, channel=None):
        self.ensure_available()
        ch = channel if channel is not None else room
        snap = self.channel_snapshot(token, room, ch)
        audience = self.authority.audience(snap)
        with self.engine.connect() as conn:
            grants = self.active_grants(conn, room, snap, ch)
            rows = conn.execute(select(escalations).where(
                *self.c.where(escalations, room, ch),
                escalations.c.actor == snap['actor'],
                escalations.c.binding == snap['fingerprint']).order_by(
                escalations.c.updated_at.desc(), escalations.c.id.desc()).limit(30)).mappings().all()
            items = []
            for row in rows:
                doc = self.c.open(row)
                if doc.get('audience') == audience:
                    items.append(self._project(row, doc))
        if self.authority.snapshot(token, room, ch, write=False) != snap:
            raise OrgError('TASK_CHANGED', 409)
        return dict(ring='channel', room_id=room, channel=ch, actor=snap['actor'],
                    personal=bool(snap.get('personal')), multi_member=len(snap.get('members') or {}) > 1,
                    can_manage=bool(snap.get('manager')), policy_version=authority_policy.policy_version(),
                    capabilities=authority_policy.catalog(), granted=grants, escalations=items)

    def read_system(self, token):
        """Control-plane view across channels the caller still belongs to."""
        self.ensure_available()
        actor = self.actor(token)
        scope = (self.namespace, self.verifier.server_name)
        with self.engine.connect() as conn:
            esc_rows = conn.execute(select(escalations).where(
                escalations.c.namespace == scope[0], escalations.c.server_name == scope[1],
                escalations.c.actor == actor).order_by(
                escalations.c.updated_at.desc(), escalations.c.id.desc()).limit(60)).mappings().all()
            grant_rows = conn.execute(select(capability_grants).where(
                capability_grants.c.namespace == scope[0], capability_grants.c.server_name == scope[1],
                capability_grants.c.actor == actor, capability_grants.c.state == 'active').order_by(
                capability_grants.c.updated_at.desc()).limit(60)).mappings().all()
        live = self.live_snapshots(token)
        items, grants = [], []
        for row in esc_rows:
            snap = live(row['room_id'], row['channel'])
            if not snap or snap['actor'] != actor or row['binding'] != snap['fingerprint']:
                continue
            doc = self.c.open(row)
            if doc.get('audience') == self.authority.audience(snap):
                items.append(self._project(row, doc))
        for row in grant_rows:
            snap = live(row['room_id'], row['channel'])
            if not snap or snap['actor'] != actor or row['binding'] != snap['fingerprint']:
                continue
            doc = self.sealed.open(self._grant_aad(row), row['document'])
            if doc.get('audience') == self.authority.audience(snap):
                grants.append(self._project_grant(row, doc))
        return dict(ring='system', actor=actor, policy_version=authority_policy.policy_version(),
                    pending_count=sum(1 for item in items if item['state'] in PENDING_STATES),
                    capabilities=authority_policy.catalog(), granted=grants, escalations=items)

    def create(self, token, room, *, channel=None, capability, request_kind='permission', scope='once',
               reason='', proposed_action='', escalation_id=None):
        self.ensure_available()
        ch = channel if channel is not None else room
        if escalation_id is not None and (not isinstance(escalation_id, str) or not ID.fullmatch(escalation_id)):
            raise OrgError('INVALID_REQUEST')
        try:
            validated = authority_policy.validate_escalation_input(
                capability=capability, request_kind=request_kind, scope=scope,
                reason=reason, proposed_action=proposed_action)
        except ValueError:
            raise OrgError('INVALID_REQUEST') from None
        snap = self.channel_snapshot(token, room, ch, write=True)
        with self.engine.begin() as conn:
            self.c.lock(conn, room, ch)
            if escalation_id is not None and conn.execute(select(escalations.c.id).where(
                    *self.c.where(escalations, room, ch), escalations.c.id == escalation_id)).first():
                # A deterministic id makes a confirmed request single-use.
                raise OrgError('ALREADY_SUBMITTED', 409)
            granted = [g['capability'] for g in self.active_grants(conn, room, snap, ch)]
            decision = authority_policy.evaluate('channel', validated['capability'], granted=granted,
                                                 request_kind=validated['request_kind'],
                                                 personal=bool(snap.get('personal')))
            multi_member = len(snap.get('members') or {}) > 1
            state = decision['initial_state']
            # A request is a record awaiting a decision; it is never pre-approved.
            # Shared or organization channels always need explicit human approval.
            if multi_member or not snap.get('personal') or validated['request_kind'] == 'develop':
                state = 'pending_human'
            elif state not in PENDING_STATES:
                state = 'pending_main_ai'
            now = int(self.c.clock())
            row = dict(**self.c.values(room, ch), id=escalation_id or uuid.uuid4().hex, actor=snap['actor'],
                       binding=snap['fingerprint'], state=state, capability=validated['capability'],
                       created_at=now, updated_at=now)
            doc = dict(audience=self.authority.audience(snap), tier=validated['tier'],
                       request_kind=validated['request_kind'], scope=validated['scope'],
                       reason=validated['reason'], proposed_action=validated['proposed_action'],
                       recommended_path=decision['recommended_path'],
                       isolated_worktree=validated['isolated_worktree'], source='human',
                       personal=bool(snap.get('personal')), multi_member=multi_member, note='',
                       terminal_slot=None, terminal_brief=None, result_summary='')
            conn.execute(insert(escalations).values(**row, document=self.c.seal(row, doc)))
        return self._project(row, doc)

    def _upsert_grant(self, conn, room, ch, snap, *, capability, tier, escalation_id, note, now):
        row = dict(**self.c.values(room, ch), capability=capability, actor=snap['actor'],
                   binding=snap['fingerprint'], state='active', updated_at=now)
        sealed = self.sealed.seal(self._grant_aad(row), dict(
            audience=self.authority.audience(snap), tier=tier, scope='channel', granted_at=now,
            escalation_id=escalation_id, note=note))
        conn.execute(upsert(conn)(capability_grants).values(**row, document=sealed).on_conflict_do_update(
            index_elements=['namespace', 'server_name', 'room_id', 'channel', 'capability'],
            set_=dict(actor=snap['actor'], binding=snap['fingerprint'], state='active', updated_at=now,
                      document=sealed)))

    def _locked_escalation(self, conn, room, ch, snap, escalation_id):
        row = conn.execute(select(escalations).where(
            *self.c.where(escalations, room, ch), escalations.c.id == escalation_id)).mappings().first()
        if not row or row['actor'] != snap['actor'] or row['binding'] != snap['fingerprint']:
            raise OrgError('NOT_FOUND', 404)
        doc = self.c.open(row)
        if doc.get('audience') != self.authority.audience(snap):
            raise OrgError('TASK_CHANGED', 409)
        return row, doc

    def resolve(self, token, room, escalation_id, decision, *, channel=None, note='', terminal_slot=None,
                result_summary='', expected_state=None):
        self.ensure_available()
        ch = channel if channel is not None else room
        if not isinstance(escalation_id, str) or not ID.fullmatch(escalation_id) or decision not in DECISIONS:
            raise OrgError('INVALID_REQUEST')
        clean_note = clean_text(note, 1000)
        clean_result = clean_text(result_summary, 4000)
        if terminal_slot is not None and terminal_slot not in authority_policy.TERMINAL_SLOTS:
            raise OrgError('INVALID_REQUEST')
        snap = self.channel_snapshot(token, room, ch, write=True)
        now = int(self.c.clock())
        with self.engine.begin() as conn:
            self.c.lock(conn, room, ch)
            row, doc = self._locked_escalation(conn, room, ch, snap, escalation_id)
            current = row['state']
            if expected_state is not None and current not in expected_state:
                raise OrgError('TASK_CHANGED', 409)
            spec = authority_policy.capability_spec(row['capability'])
            if decision in ('approve_once', 'approve_channel'):
                if current not in PENDING_STATES:
                    raise OrgError('TASK_CHANGED', 409)
                next_state = 'approved_once'
                if decision == 'approve_channel':
                    if 'channel' not in spec['grantable_scopes'] or doc['tier'] == 'L3':
                        raise OrgError('INVALID_REQUEST')
                    if doc['tier'] == 'L2' and not self.read_policy(conn, snap['actor'])['allow_channel_grants_l2']:
                        raise OrgError('POLICY_DISABLED', 409)
                    next_state = 'approved_channel'
                    self._upsert_grant(conn, room, ch, snap, capability=row['capability'], tier=doc['tier'],
                                       escalation_id=escalation_id, note=clean_note, now=now)
            elif decision == 'escalate_human':
                if current != 'pending_main_ai':
                    raise OrgError('TASK_CHANGED', 409)
                next_state = 'pending_human'
            elif decision == 'dispatch_terminal':
                if current not in PENDING_STATES | {'approved_once', 'approved_channel'}:
                    raise OrgError('TASK_CHANGED', 409)
                next_state = 'dispatched_terminal'
                doc['terminal_slot'] = terminal_slot or 'main-ai'
                doc['terminal_brief'] = authority_policy.build_terminal_brief(
                    escalation_id=escalation_id, room_id=ch, capability=row['capability'],
                    request_kind=doc['request_kind'], reason=doc['reason'],
                    proposed_action=doc.get('proposed_action', ''),
                    isolated_worktree=bool(doc.get('isolated_worktree', False)), note=clean_note)
            elif decision == 'complete':
                if not clean_result:
                    raise OrgError('INVALID_REQUEST')
                if current not in {'approved_once', 'approved_channel', 'dispatched_terminal'}:
                    raise OrgError('TASK_CHANGED', 409)
                next_state = 'completed'
                doc['result_summary'] = clean_result
            else:
                if current not in ACTIVE_STATES:
                    raise OrgError('TASK_CHANGED', 409)
                next_state = 'denied' if decision == 'deny' else 'cancelled'
            if clean_note:
                doc['note'] = clean_note
            updated = dict(row, state=next_state, updated_at=now)
            conn.execute(update(escalations).where(
                *self.c.where(escalations, room, ch), escalations.c.id == escalation_id,
                escalations.c.state == current).values(
                state=next_state, updated_at=now, document=self.c.seal(updated, doc)))
            return self._project(updated, doc)

    def revoke_grant(self, token, room, capability, *, channel=None):
        self.ensure_available()
        ch = channel if channel is not None else room
        try:
            authority_policy.capability_spec(capability)
        except ValueError:
            raise OrgError('INVALID_REQUEST') from None
        snap = self.channel_snapshot(token, room, ch, write=True)
        now = int(self.c.clock())
        with self.engine.begin() as conn:
            self.c.lock(conn, room, ch)
            row = conn.execute(select(capability_grants).where(
                *self.c.where(capability_grants, room, ch),
                capability_grants.c.capability == capability)).mappings().first()
            if not row or row['actor'] != snap['actor'] or row['binding'] != snap['fingerprint']:
                raise OrgError('NOT_FOUND', 404)
            doc = self.sealed.open(self._grant_aad(row), row['document'])
            if doc.get('audience') != self.authority.audience(snap):
                raise OrgError('TASK_CHANGED', 409)
            updated = dict(row, state='revoked', updated_at=now)
            conn.execute(update(capability_grants).where(
                *self.c.where(capability_grants, room, ch), capability_grants.c.capability == capability).values(
                state='revoked', updated_at=now, document=self.sealed.seal(self._grant_aad(updated), doc)))
        return dict(capability=capability, room_id=room, channel=ch, state='revoked', updated_at=now)
