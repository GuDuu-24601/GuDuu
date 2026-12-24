# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Main AI supervisor: channel watch rules, encrypted attention inbox and briefing.

Scans are deterministic and never call a model. They run only on an explicit
request with the caller's token, so each watched channel's live membership is
rechecked first; there is no background worker on this node. Connector
adapters (read-only) run before the database transaction so no lock is held
during network I/O, and adapter failures are dropped rather than retried.
Turn snippets follow each turn's audience, never the watcher's wish.
"""
import hashlib
import json
import uuid
from sqlalchemy import inspect, insert, select, update

from . import main_ai_authority as authority_policy
from .channel_ai_agent_schema import jobs
from .channel_ai_schema import turns
from .main_ai_control_schema import attention_items, escalations, watch_rules
from .main_ai_escalations import ControlBase, ID, clean_text, upsert
from .service import OrgError

SOURCE_TYPES = ('channel_state', 'connector.email', 'connector.github')
PRIORITIES = ('urgent', 'action_needed', 'fyi')
PRIORITY_ORDER = {'urgent': 0, 'action_needed': 1, 'fyi': 2}
CATEGORIES = ('email', 'task_waiting', 'task_delivered', 'escalation', 'channel_activity', 'connector')
ITEM_ACTIONS = ('handle', 'snooze', 'dismiss', 'reopen')
MIN_INTERVAL, MAX_INTERVAL = 60, 86400


def required_text(value, limit):
    cleaned = clean_text(value, limit)
    if not cleaned:
        raise OrgError('INVALID_REQUEST')
    return cleaned


def dedupe_hash(room, category, key):
    return hashlib.sha256(json.dumps([room, category, key], ensure_ascii=False, separators=(',', ':')).encode()).hexdigest()


class MainAISupervisor(ControlBase):
    def __init__(self, service):
        super().__init__(service)
        self.adapters = {}

    def register_adapter(self, source_type, adapter):
        if source_type not in SOURCE_TYPES:
            raise ValueError('invalid_source_type')
        self.adapters[source_type] = adapter

    def available(self):
        insp = inspect(self.engine)
        return all(insp.has_table(t.name) for t in (watch_rules, attention_items))

    def ensure_available(self):
        if not self.available():
            raise OrgError('SUPERVISOR_UNAVAILABLE', 503)

    def _escalations(self):
        escalator = getattr(self.service, 'escalations', None)
        return escalator if escalator is not None and escalator.available() else None

    def read_policy(self, conn, actor):
        escalator = self._escalations()
        return escalator.read_policy(conn, actor) if escalator else authority_policy.default_policy()

    def update_policy(self, token, updates):
        escalator = self._escalations()
        if escalator is None:
            raise OrgError('AUTHORITY_UNAVAILABLE', 503)
        return escalator.update_policy(token, updates)

    @staticmethod
    def _watch_aad(row):
        return ['main-ai-watch-v1', row['namespace'], row['server_name'], row['room_id'], row['channel'], row['actor']]

    @staticmethod
    def _project_watch(row, doc):
        return dict(room_id=row['room_id'], channel=row['channel'], source_type=row['source_type'],
                    enabled=bool(row['enabled']), interval_seconds=int(row['interval_seconds']),
                    next_check_at=int(row['next_check_at']), updated_at=int(row['updated_at']),
                    label=doc.get('label', ''), last_checked_at=doc.get('last_checked_at'),
                    last_turn_sequence=int(doc.get('last_turn_sequence', 0)))

    @staticmethod
    def _project_item(row, doc, now=None):
        state = row['state']
        if now is not None and state == 'snoozed' and row['snooze_until'] <= now:
            state = 'open'
        return dict(id=row['id'], room_id=row['room_id'], channel=row['channel'], state=state,
                    priority=row['priority'], category=row['category'], title=doc['title'], summary=doc['summary'],
                    source_label=doc.get('source_label', ''), recommended_action=doc.get('recommended_action', ''),
                    task_id=doc.get('task_id'), escalation_id=doc.get('escalation_id'),
                    external_ref=doc.get('external_ref', ''), resolution_note=doc.get('resolution_note', ''),
                    snooze_until=int(row['snooze_until']), created_at=int(row['created_at']),
                    updated_at=int(row['updated_at']))

    def _owned_watch(self, conn, room, ch, snap):
        row = conn.execute(select(watch_rules).where(*self.c.where(watch_rules, room, ch),
                                                     watch_rules.c.actor == snap['actor'])).mappings().first()
        if not row or row['binding'] != snap['fingerprint']:
            return None, None
        doc = self.sealed.open(self._watch_aad(row), row['document'])
        if doc.get('audience') != self.authority.audience(snap):
            return None, None
        return row, doc

    def upsert_watch(self, token, room, *, channel=None, source_type='channel_state', enabled=True,
                     interval_seconds=900, label=''):
        self.ensure_available()
        ch = channel if channel is not None else room
        if source_type not in SOURCE_TYPES or type(enabled) is not bool:
            raise OrgError('INVALID_REQUEST')
        if type(interval_seconds) is not int or not MIN_INTERVAL <= interval_seconds <= MAX_INTERVAL:
            raise OrgError('INVALID_REQUEST')
        clean_label = clean_text(label, 120)
        snap = self.channel_snapshot(token, room, ch, write=True)
        now = int(self.c.clock())
        with self.engine.begin() as conn:
            self.c.lock(conn, room, ch)
            _, prior = self._owned_watch(conn, room, ch, snap)
            prior = prior or {}
            doc = dict(audience=self.authority.audience(snap), label=clean_label or prior.get('label', ''),
                       last_checked_at=prior.get('last_checked_at'),
                       last_turn_sequence=int(prior.get('last_turn_sequence', 0)))
            row = dict(**self.c.values(room, ch), actor=snap['actor'], binding=snap['fingerprint'],
                       source_type=source_type, enabled=1 if enabled else 0, interval_seconds=interval_seconds,
                       next_check_at=now + interval_seconds if enabled else 0, updated_at=now)
            sealed = self.sealed.seal(self._watch_aad(row), doc)
            keys = ('namespace', 'server_name', 'room_id', 'channel', 'actor')
            changes = {k: v for k, v in row.items() if k not in keys}
            conn.execute(upsert(conn)(watch_rules).values(**row, document=sealed).on_conflict_do_update(
                index_elements=list(keys), set_=dict(changes, document=sealed)))
        return self._project_watch(row, doc)

    def _upsert_item(self, conn, room, ch, actor, binding, audience, *, category, priority, dedupe_key, title,
                     summary, now, source_label='', recommended_action='', task_id=None, escalation_id=None,
                     external_ref=''):
        existing = conn.execute(select(attention_items).where(
            *self.c.where(attention_items, room, ch), attention_items.c.actor == actor,
            attention_items.c.binding == binding, attention_items.c.dedupe_key == dedupe_key)).mappings().first()
        if existing:
            doc = self.c.open(existing)
            if existing['state'] in {'handled', 'dismissed'}:
                return
            doc.update(title=title, summary=summary, source_label=source_label or doc.get('source_label', ''),
                       recommended_action=recommended_action or doc.get('recommended_action', ''),
                       task_id=task_id or doc.get('task_id'), escalation_id=escalation_id or doc.get('escalation_id'),
                       external_ref=external_ref or doc.get('external_ref', ''))
            woke = existing['state'] == 'snoozed' and existing['snooze_until'] <= now
            state = 'open' if woke else existing['state']
            updated = dict(existing, state=state, priority=priority, updated_at=now)
            conn.execute(update(attention_items).where(
                *self.c.where(attention_items, room, ch), attention_items.c.id == existing['id']).values(
                state=state, priority=priority, updated_at=now, document=self.c.seal(updated, doc)))
            return
        row = dict(**self.c.values(room, ch), id=uuid.uuid4().hex, actor=actor, binding=binding, state='open',
                   priority=priority, category=category, dedupe_key=dedupe_key, created_at=now, updated_at=now,
                   snooze_until=0)
        doc = dict(audience=audience, title=title, summary=summary, source_label=source_label,
                   recommended_action=recommended_action, task_id=task_id, escalation_id=escalation_id,
                   external_ref=external_ref, resolution_note='')
        conn.execute(insert(attention_items).values(**row, document=self.c.seal(row, doc)))

    def _adapter_signals(self, watch_row):
        adapter = self.adapters.get(watch_row['source_type'])
        if adapter is None:
            return []
        try:
            signals = adapter(room=watch_row['channel'], actor=watch_row['actor'])
        except Exception:
            return []
        return [s for s in (signals or [])[:20] if isinstance(s, dict)]

    def _scan_in_tx(self, conn, row, doc, snap, signals, now):
        room, ch, actor, binding = row['room_id'], row['channel'], row['actor'], row['binding']
        audience = doc['audience']
        label = doc.get('label') or ch
        item = lambda **kw: self._upsert_item(conn, room, ch, actor, binding, audience, now=now, **kw)

        for snoozed in conn.execute(select(attention_items).where(
                *self.c.where(attention_items, room, ch), attention_items.c.actor == actor,
                attention_items.c.binding == binding, attention_items.c.state == 'snoozed',
                attention_items.c.snooze_until <= now)).mappings().all():
            updated = dict(snoozed, state='open', snooze_until=0, updated_at=now)
            conn.execute(update(attention_items).where(
                *self.c.where(attention_items, room, ch), attention_items.c.id == snoozed['id']).values(
                state='open', snooze_until=0, updated_at=now, document=self.c.seal(updated, self.c.open(snoozed))))

        insp = inspect(conn)
        if insp.has_table(escalations.name):
            for esc in conn.execute(select(escalations).where(
                    *self.c.where(escalations, room, ch), escalations.c.actor == actor,
                    escalations.c.binding == binding,
                    escalations.c.state.in_(['pending_main_ai', 'pending_human', 'dispatched_terminal', 'uncertain']))).mappings():
                edoc = self.c.open(esc)
                if edoc.get('audience') != audience:
                    continue
                item(category='escalation', priority='urgent' if edoc.get('tier') == 'L3' else 'action_needed',
                     dedupe_key=dedupe_hash(ch, 'escalation', esc['id']),
                     title=f"Authority request: {esc['capability']} ({edoc.get('tier', 'L2')})",
                     summary=edoc.get('reason', '')[:400] or 'Authority request awaiting a decision.',
                     source_label=label, escalation_id=esc['id'],
                     recommended_action=edoc.get('proposed_action', '') or 'Review and approve or deny in Main AI Authority.')

        for job in conn.execute(select(jobs).where(
                *self.c.where(jobs, room, ch), jobs.c.actor == actor, jobs.c.binding == binding,
                jobs.c.state.in_(['waiting', 'paused', 'budget', 'delivered', 'uncertain']))).mappings():
            jdoc = self.c.open(job)
            if not isinstance(jdoc.get('audience'), dict) or not self.authority.visible(snap, jdoc['audience']):
                continue
            delivered = job['state'] == 'delivered'
            category = 'task_delivered' if delivered else 'task_waiting'
            plan = jdoc.get('plan') if isinstance(jdoc.get('plan'), dict) else {}
            summary = str(jdoc.get('reason') or plan.get('goal') or 'Review channel task status.')[:400]
            item(category=category, priority='action_needed',
                 dedupe_key=dedupe_hash(ch, category, f"{job['id']}:{job['version']}"),
                 title=f'Task ready for acceptance in {label}' if delivered else f"Task {job['state']} in {label}",
                 summary=summary, source_label=label, task_id=job['id'],
                 recommended_action='Review and accept delivery.' if delivered else 'Review task state and confirm continuation.')

        last = int(doc.get('last_turn_sequence', 0))
        new = conn.execute(select(turns).where(*self.c.where(turns, room, ch), turns.c.sequence > last)
                           .order_by(turns.c.sequence.asc()).limit(20)).mappings().all()
        visible = []
        for turn in new:
            try:
                turn_audience = json.loads(turn['audience'])
            except (TypeError, ValueError):
                continue
            if isinstance(turn_audience, dict) and self.authority.visible(snap, turn_audience):
                visible.append(turn)
        if new:
            doc['last_turn_sequence'] = max(int(t['sequence']) for t in new)
        if visible:
            snippet = str(self.c.open(visible[-1]).get('text') or '')[:240]
            item(category='channel_activity', priority='fyi',
                 dedupe_key=dedupe_hash(ch, 'channel_activity', f"seq:{visible[-1]['sequence']}"),
                 title=f'{len(visible)} new update(s) in {label}',
                 summary=snippet or 'New activity recorded in watched channel.', source_label=label,
                 recommended_action='Review channel updates or discuss with Main AI.')

        for signal in signals:
            title = str(signal.get('title') or '').strip()[:200]
            if not title:
                continue
            category = signal.get('category') if signal.get('category') in CATEGORIES else 'connector'
            ref = str(signal.get('external_ref') or title)[:160]
            item(category=category,
                 priority=signal.get('priority') if signal.get('priority') in PRIORITIES else 'action_needed',
                 dedupe_key=dedupe_hash(ch, category, ref), title=title,
                 summary=str(signal.get('summary') or '').strip()[:1000] or title,
                 source_label=str(signal.get('source_label') or label)[:120],
                 recommended_action=str(signal.get('recommended_action') or '')[:400], external_ref=ref)

        doc['last_checked_at'] = now
        updated = dict(row, next_check_at=now + int(row['interval_seconds']), updated_at=now)
        conn.execute(update(watch_rules).where(*self.c.where(watch_rules, room, ch), watch_rules.c.actor == actor).values(
            next_check_at=updated['next_check_at'], updated_at=now,
            document=self.sealed.seal(self._watch_aad(updated), doc)))

    def _scan_one(self, token, room, ch, *, required):
        """Scan one owned watch; system scans skip channels that fail the live recheck."""
        try:
            snap = self.channel_snapshot(token, room, ch, write=True)
        except OrgError:
            if required:
                raise
            return
        with self.engine.connect() as conn:
            row, _ = self._owned_watch(conn, room, ch, snap)
        if row is None:
            if required:
                raise OrgError('NOT_FOUND', 404)
            return
        if not required and not row['enabled']:
            return
        signals = self._adapter_signals(row)
        now = int(self.c.clock())
        with self.engine.begin() as conn:
            self.c.lock(conn, room, ch)
            live, doc = self._owned_watch(conn, room, ch, snap)
            if live is None or live['source_type'] != row['source_type']:
                if required:
                    raise OrgError('TASK_CHANGED', 409)
                return
            self._scan_in_tx(conn, live, doc, snap, signals, now)

    def scan_now(self, token, room=None, *, channel=None):
        self.ensure_available()
        if room is not None:
            ch = channel if channel is not None else room
            self._scan_one(token, room, ch, required=True)
            return self.read_channel(token, room, ch)
        actor = self.actor(token)
        with self.engine.connect() as conn:
            rows = conn.execute(select(watch_rules.c.room_id, watch_rules.c.channel).where(
                watch_rules.c.namespace == self.namespace, watch_rules.c.server_name == self.verifier.server_name,
                watch_rules.c.actor == actor, watch_rules.c.enabled == 1).limit(60)).all()
        for room_id, channel_id in rows:
            self._scan_one(token, room_id, channel_id, required=False)
        return self.read_system(token)

    def ingest_signal(self, token, room, *, channel=None, category, priority, title, summary, external_ref='',
                      recommended_action='', source_label=''):
        """Record a user-supplied, untrusted signal in the caller's own inbox."""
        self.ensure_available()
        ch = channel if channel is not None else room
        if category not in CATEGORIES or priority not in PRIORITIES:
            raise OrgError('INVALID_REQUEST')
        clean = dict(title=required_text(title, 200), summary=required_text(summary, 1000),
                     external_ref=clean_text(external_ref, 160), recommended_action=clean_text(recommended_action, 400),
                     source_label=clean_text(source_label, 120) or ch)
        snap = self.channel_snapshot(token, room, ch, write=True)
        now = int(self.c.clock())
        dedupe = dedupe_hash(ch, category, clean['external_ref'] or clean['title'])
        with self.engine.begin() as conn:
            self.c.lock(conn, room, ch)
            self._upsert_item(conn, room, ch, snap['actor'], snap['fingerprint'], self.authority.audience(snap),
                              category=category, priority=priority, dedupe_key=dedupe, now=now, **clean)
            row = conn.execute(select(attention_items).where(
                *self.c.where(attention_items, room, ch), attention_items.c.actor == snap['actor'],
                attention_items.c.binding == snap['fingerprint'],
                attention_items.c.dedupe_key == dedupe)).mappings().one()
            return self._project_item(row, self.c.open(row))

    def act_on_item(self, token, room, item_id, action, *, channel=None, note='', snooze_seconds=3600):
        self.ensure_available()
        ch = channel if channel is not None else room
        if not isinstance(item_id, str) or not ID.fullmatch(item_id) or action not in ITEM_ACTIONS:
            raise OrgError('INVALID_REQUEST')
        if action == 'snooze' and (type(snooze_seconds) is not int or not 60 <= snooze_seconds <= 7 * 86400):
            raise OrgError('INVALID_REQUEST')
        clean_note = clean_text(note, 1000)
        snap = self.channel_snapshot(token, room, ch, write=True)
        now = int(self.c.clock())
        with self.engine.begin() as conn:
            self.c.lock(conn, room, ch)
            row = conn.execute(select(attention_items).where(
                *self.c.where(attention_items, room, ch), attention_items.c.id == item_id)).mappings().first()
            if not row or row['actor'] != snap['actor'] or row['binding'] != snap['fingerprint']:
                raise OrgError('NOT_FOUND', 404)
            doc = self.c.open(row)
            if doc.get('audience') != self.authority.audience(snap):
                raise OrgError('TASK_CHANGED', 409)
            state = {'handle': 'handled', 'dismiss': 'dismissed', 'snooze': 'snoozed', 'reopen': 'open'}[action]
            snooze_until = now + snooze_seconds if action == 'snooze' else 0
            if clean_note:
                doc['resolution_note'] = clean_note
            updated = dict(row, state=state, snooze_until=snooze_until, updated_at=now)
            conn.execute(update(attention_items).where(
                *self.c.where(attention_items, room, ch), attention_items.c.id == item_id).values(
                state=state, snooze_until=snooze_until, updated_at=now, document=self.c.seal(updated, doc)))
        return self._project_item(updated, doc)

    @staticmethod
    def build_briefing(items, watches):
        open_items = sorted((i for i in items if i['state'] == 'open'),
                            key=lambda i: (PRIORITY_ORDER.get(i['priority'], 9), -i['updated_at']))
        lines = [f"{n}. [{i['priority']}] ({i.get('source_label') or i['room_id']} · {i['category']}) "
                 f"{i['title']} — {i['summary'][:160]}" for n, i in enumerate(open_items[:8], start=1)]
        prompt = ('Review these watched channel items and propose concrete next steps for each '
                  '(ask my approval before any external write or terminal execution):\n' + '\n'.join(lines))[:3800]
        return dict(watched_count=sum(1 for w in watches if w['enabled']), open_count=len(open_items),
                    urgent_count=sum(1 for i in open_items if i['priority'] == 'urgent'),
                    action_needed_count=sum(1 for i in open_items if i['priority'] == 'action_needed'),
                    highlights=open_items[:5], discuss_prompt=prompt if lines else '')

    def read_channel(self, token, room, channel=None):
        self.ensure_available()
        ch = channel if channel is not None else room
        snap = self.channel_snapshot(token, room, ch)
        audience = self.authority.audience(snap)
        now = int(self.c.clock())
        with self.engine.connect() as conn:
            wrow, wdoc = self._owned_watch(conn, room, ch, snap)
            rows = conn.execute(select(attention_items).where(
                *self.c.where(attention_items, room, ch), attention_items.c.actor == snap['actor'],
                attention_items.c.binding == snap['fingerprint']).order_by(
                attention_items.c.updated_at.desc(), attention_items.c.id.desc()).limit(30)).mappings().all()
            items = []
            for row in rows:
                doc = self.c.open(row)
                if doc.get('audience') == audience:
                    items.append(self._project_item(row, doc, now))
        return dict(ring='channel', room_id=room, channel=ch, can_manage=bool(snap.get('manager')),
                    watch=self._project_watch(wrow, wdoc) if wrow else None, attention=items)

    def read_system(self, token):
        self.ensure_available()
        actor = self.actor(token)
        now = int(self.c.clock())
        scope = (self.namespace, self.verifier.server_name)
        with self.engine.connect() as conn:
            policy = self.read_policy(conn, actor)
            wrows = conn.execute(select(watch_rules).where(
                watch_rules.c.namespace == scope[0], watch_rules.c.server_name == scope[1],
                watch_rules.c.actor == actor).order_by(watch_rules.c.updated_at.desc()).limit(60)).mappings().all()
            arows = conn.execute(select(attention_items).where(
                attention_items.c.namespace == scope[0], attention_items.c.server_name == scope[1],
                attention_items.c.actor == actor).order_by(
                attention_items.c.updated_at.desc(), attention_items.c.id.desc()).limit(80)).mappings().all()
        live = self.live_snapshots(token)
        watches, items = [], []
        for row in wrows:
            snap = live(row['room_id'], row['channel'])
            if not snap or snap['actor'] != actor or row['binding'] != snap['fingerprint']:
                continue
            doc = self.sealed.open(self._watch_aad(row), row['document'])
            if doc.get('audience') == self.authority.audience(snap):
                watches.append(self._project_watch(row, doc))
        for row in arows:
            snap = live(row['room_id'], row['channel'])
            if not snap or snap['actor'] != actor or row['binding'] != snap['fingerprint']:
                continue
            doc = self.c.open(row)
            if doc.get('audience') == self.authority.audience(snap):
                items.append(self._project_item(row, doc, now))
        items.sort(key=lambda i: (i['state'] != 'open', PRIORITY_ORDER.get(i['priority'], 9), -i['updated_at']))
        return dict(ring='system', actor=actor, policy=policy, watches=watches, attention=items,
                    briefing=self.build_briefing(items, watches))
