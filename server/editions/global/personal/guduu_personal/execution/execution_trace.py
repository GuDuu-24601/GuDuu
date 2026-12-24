# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Encrypted owner-scoped execution diagnostics, without prompts or credentials.

Thirty-day retention, capped at 256 events per source turn. A missing final event
means observation was interrupted, never that an operation may be replayed.
"""
from contextlib import contextmanager
from contextvars import ContextVar
import hashlib
import json
import sqlite3
import logging
import time
import uuid
import re

from guduu_personal.execution import failure_reasons

_analysis = ContextVar('personal_trace_analysis', default=None)
_scope = ContextVar('personal_execution_trace', default=None)
# Step timings are held in memory: several timed steps run inside an open database
# transaction, so they are written with the next ordinary event instead.
_pending = ContextVar('personal_trace_phases', default=None)
EVENTS = frozenset({'request_started', 'generation_finished', 'request_finished', 'context_component', 'context_checked', 'context_rejected',
                    'model_started', 'model_dispatched', 'analysis_dispatched', 'authorization_snapshot', 'model_finished', 'model_failed', 'checkpoint_reused',
                    'checkpoint_uncertain', 'tool_started', 'tool_finished', 'tool_failed', 'phase_timed'})
# Fixed step names for latency diagnosis; durations only, never content.
PHASES = frozenset({'identity_check', 'tools_offered', 'goal_context', 'idea_context',
                    'notification_status', 'judgment_preview', 'judgment', 'private_memories', 'plain_answer',
                    'model_route', 'platform_catalog', 'platform_resolve', 'platform_other',
                    # Before the turn exists: renewal, request checks and admission.
                    'github_renewal', 'request_checks', 'request_recovery', 'account_action', 'admission',
                    # Inside model routing.
                    'route_funding', 'route_free', 'route_entitlement', 'route_mail', 'route_credentials',
                    'route_eligible', 'route_meter'})
PRE_LIMIT = 32
# Timings per turn, so they never push the request's own events out of the 256 kept.
TURN_LIMIT = 96


def install(c):
    c.execute('CREATE TABLE IF NOT EXISTS personal_execution_trace (actor TEXT,turn TEXT,id TEXT,created REAL,document TEXT,PRIMARY KEY(actor,turn,id))')
    c.execute('CREATE INDEX IF NOT EXISTS personal_trace_age ON personal_execution_trace(created)')


def _request_steps():
    """Steps timed before the turn existed, held for this HTTP request only."""
    try:
        import flask
        if flask.has_request_context():
            return flask.g.setdefault('personal_trace_pre', [])
    except ImportError:
        pass
    return None


def begin(host, actor, turn):
    # Timings never carry over from an earlier request on the same thread; steps of
    # this request timed before the turn existed join it.
    early = _request_steps()
    held = list(early or ())
    if early:
        early.clear()
    _pending.set([(actor, turn), time.time(), held[:TURN_LIMIT], 0])
    return _scope.set((host, actor, turn))


def end(token):
    _pending.set(None)
    _scope.reset(token)


def _emit(event, *, context=None, usage=None, duration_ms=None, status=None, reference=None, attempt=None, reason=None, replay_shape=None, attribution=None):
    scope = _scope.get()
    if scope is None:
        return
    if event not in EVENTS:
        raise ValueError('INVALID_TRACE_EVENT')
    host, actor, turn = scope
    doc = {'version': 1, 'event': event}
    if attribution is not None:
        doc["attribution"] = attribution
    if status in ('succeeded', 'uncertain', 'budget_paused', 'stopped', 'failed', 'discarded', 'not_dispatched', 'returned'):
        doc['status'] = status
    if isinstance(attempt,str) and re.fullmatch('[a-f0-9]{32}',attempt):
        doc['attempt']=attempt
    if reason in ('CONTEXT_MESSAGE_COUNT','CONTEXT_MESSAGE_LIMIT','CONTEXT_TOTAL_LIMIT','CONTEXT_BYTE_LIMIT',
                  'MODEL_OUTPUT_TRUNCATED', 'MODEL_503_NEAR_OUTPUT_LIMIT') or reason in failure_reasons.MODEL | failure_reasons.TOOL:
        doc['reason']=reason
    if reference is not None:
        # References are correlators only; never persist arbitrary exception text.
        doc['reference_sha256'] = hashlib.sha256(str(reference).encode()).hexdigest()
    if type(duration_ms) is int:
        doc['duration_ms'] = max(0, min(duration_ms, 86400000))
    if type(usage) is dict:
        doc['usage'] = {k: usage[k] for k in ('prompt_tokens', 'completion_tokens', 'total_tokens')
                        if type(usage.get(k)) is int and 0 <= usage[k] <= 10**9}
    if type(context) is dict:
        doc['context'] = {k: context[k] for k in ('message_count', 'system_chars', 'total_chars', 'text_json_bytes', 'native', 'capabilities', 'goals', 'associations', 'memories', 'rules', 'skill', 'tools')
                          if type(context.get(k)) is int and context[k] >= 0}
    if replay_shape is not None:
        import context_replay
        doc['replay_shape'] = context_replay.validate(replay_shape)
    now = time.time()
    held = _pending.get()
    rows = []
    if held is not None and held[0] == (actor, turn):
        if event == 'request_started':
            # Readers expect the request to open the trace: steps are written after it.
            held[1] = now + 1e-6
        else:
            rows, held[2][:] = [(record, max(created, held[1])) for record, created in held[2]], []
            held[3] += len(rows)
    rows.append((doc, now))
    with host.database() as c:
        # Diagnostic records are subordinate to retained source conversations.
        source = c.execute('SELECT thread FROM turns WHERE actor=? AND id=?', (actor, turn)).fetchone()
        if not source or c.execute('SELECT 1 FROM deleted_conversations WHERE actor=? AND id=?', (actor, source['thread'])).fetchone():
            return
        install(c)
        c.execute('DELETE FROM personal_execution_trace WHERE created<?', (now - 30 * 86400,))
        for record, created in rows:
            identity = uuid.uuid4().hex
            c.execute('INSERT INTO personal_execution_trace VALUES(?,?,?,?,?)',
                      (actor, turn, identity, created, host.seal(actor, 'trace:' + turn + ':' + identity, record)))
        c.execute('DELETE FROM personal_execution_trace WHERE actor=? AND turn=? AND id NOT IN '
                  '(SELECT id FROM personal_execution_trace WHERE actor=? AND turn=? ORDER BY created DESC,id DESC LIMIT 256)',
                  (actor, turn, actor, turn))


def query(host, actor, body):
    if set(body) != {'action', 'turn'} or type(body.get('turn')) is not str or len(body['turn']) > 100:
        raise host.Rejected('INVALID_REQUEST')
    with host.database() as c:
        turn = body['turn']
        source = c.execute('SELECT thread,status,document FROM turns WHERE actor=? AND id=?', (actor, turn)).fetchone()
        if not source or c.execute('SELECT 1 FROM deleted_conversations WHERE actor=? AND id=?', (actor, source['thread'])).fetchone():
            raise host.Rejected('NOT_FOUND', 404)
        install(c)
        rows = c.execute('SELECT * FROM personal_execution_trace WHERE actor=? AND turn=? AND created>=? ORDER BY created,id',
                         (actor, turn, time.time() - 30 * 86400)).fetchall()
        events = [dict(host.unseal(actor, 'trace:' + turn + ':' + r['id'], r['document']), at=r['created']) for r in rows]
        # Internal join keys are not part of the client diagnostics contract.
        events = [event for event in events if event["event"] != "analysis_dispatched"]
        for event in events:
            event.pop("attribution", None)
        doc = host.unseal(actor, turn, source['document'])
        # Existing encrypted turn receipts remain the authority; do not copy their content.
        links = {key: doc[key] for key in ('connection_task_id',) if isinstance(doc.get(key), str)}
        revisions = {key: doc[key] for key in ('memory_revision', 'rules_revision', 'skills_revision') if type(doc.get(key)) is int}
    if host.identify() != actor:
        raise host.Rejected('LOGIN_REQUIRED', 401)
    return host.jsonify({'turn': turn, 'status': source['status'], 'events': events, 'links': links,
                         'context_revisions': revisions, 'retention_days': 30,
                         'observation_complete': bool(events and events[0]['event']=='request_started' and events[-1]['event']=='request_finished'),
                         'diagnostics_are_completion_evidence': False})


@contextmanager
def timed(phase):
    """Record how long one fixed step took, including when it raises; also a decorator."""
    if phase not in PHASES:
        raise ValueError('INVALID_TRACE_PHASE')
    started = time.monotonic()
    try:
        yield
    finally:
        elapsed = int((time.monotonic() - started) * 1000)
        record = ({'version': 1, 'event': 'phase_timed', 'phase': phase,
                   'duration_ms': max(0, min(elapsed, 86400000))}, time.time())
        scope, held = _scope.get(), _pending.get()
        if scope is not None and held is not None and held[0] == scope[1:]:
            if held[3] + len(held[2]) < TURN_LIMIT:
                held[2].append(record)
        elif scope is None:
            early = _request_steps()
            if early is not None and len(early) < PRE_LIMIT:
                early.append(record)


def emit(event, **fields):
    # Observability cannot turn a successful external operation into a retryable
    # failure. Missing observations remain explicitly missing in the owner query.
    try:
        _emit(event, **fields)
    except (sqlite3.Error, OSError):
        logging.getLogger(__name__).warning('Execution diagnostics unavailable')


def purge(host):
    """Remove expired/orphaned diagnostics even when no new turns are submitted."""
    from guduu_personal.execution import execution_replay
    replay_removed=execution_replay.purge(host)
    with host.database() as c:
        if not c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='personal_execution_trace'").fetchone():
            return replay_removed
        return replay_removed + c.execute("""DELETE FROM personal_execution_trace AS e WHERE created<? OR NOT EXISTS
            (SELECT 1 FROM turns t WHERE t.actor=e.actor AND t.id=e.turn AND NOT EXISTS
             (SELECT 1 FROM deleted_conversations d WHERE d.actor=t.actor AND d.id=t.thread))""",
                         (time.time() - 30 * 86400,)).rowcount

def fingerprint(value):
    return hashlib.sha256(value.encode()).hexdigest()


def dispatch(meter, task):
    """Add only bounded identifiers to the existing encrypted trace."""
    background = _analysis.get()
    scope = background[:3] if background else _scope.get()
    if not scope or scope[1] != meter.owner or not scope[2]:
        return
    route = getattr(meter, "route_metadata", None) or {}
    info = {"version": 1, "task": fingerprint(task) if type(task) is str else None,
            "role": "foreground"}
    if route.get("task_type") in ("general", "coding", "reasoning", "writing", "vision",
                                   "video", "long_context"):
        info["task_type"] = route["task_type"]
    for key in ("policy_version", "model_id", "revision"):
        if type(route.get(key)) is str and route[key]:
            info[key] = fingerprint(route[key])
    if background:
        _, _, _, report, parent, runs, index = background
        info.update(report=report, parent=parent, runs=runs, child=index,
                    role="synthesis" if index is None else "analyst")
    if getattr(meter, "shadow_route", None):
        try:
            from guduu_personal.models.shadow_routing import projection, compare
            shadow = projection(meter.shadow_route)
            if shadow and background:
                shadow = compare(info.get("task_type"), shadow["current"], hold="background")
            if shadow:
                info["shadow"] = shadow
        except Exception:
            # Always preserve the original dispatch evidence.
            pass
    token = _scope.set(scope)
    try:
        emit("analysis_dispatched" if background else "model_dispatched",
             attempt=meter.identity, reference=meter.model, attribution=info)
    finally:
        _scope.reset(token)
