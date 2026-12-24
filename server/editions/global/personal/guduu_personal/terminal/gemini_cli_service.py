# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Opt-in Gemini CLI protocol edge. No personal ADC or unmetered fallback.

The host provisions a short-lived account/task/model-bound session after login.
This module never grants credits. The isolated harness supplies a separate Store;
production hosts must supply their existing account journal and revocation guard.
Google credentials and catalog resolution remain inside the platform process.
"""
import fcntl
import hashlib
import hmac
import json
import os
import re
import sqlite3
import threading
import time
import traceback
import uuid
from pathlib import Path

from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from flask import Flask, Response, jsonify, request
from guduu_personal.billing.model_prices import receipt
from guduu_personal.billing.usage_transport import MeteredCall
from guduu_personal.billing.weekly_usage import UsageError

from guduu_personal.terminal.gemini_cli_protocol import MAX_BODY, MAX_OUTPUT, MODELS, canonical, clean_request, native_usage


class UpstreamRejected(RuntimeError):
    """The platform refused the request before any provider dispatch.

    Raise this only when the upstream response proves no generation was
    produced or billed. Any other failure after dispatch stays uncertain.
    """


_SESSION_LOCKS = {}
_SESSION_LOCKS_GUARD = threading.Lock()


def _session_lock(path):
    # Sessions are rebuilt per request, so the single-writer lock must be shared
    # by every Session object for the same request journal in this process.
    with _SESSION_LOCKS_GUARD:
        return _SESSION_LOCKS.setdefault(str(path), threading.Lock())


class Session:
    def __init__(self, *, root, token, actor, task, model, journal, upstream, guard,
                 expires, encryption_key, clock=time.time, meter_factory=None, upstream_meter=None):
        if model not in MODELS or len(token) < 32 or len(encryption_key) != 32:
            raise ValueError('INVALID_SESSION')
        self.root, self.actor, self.task, self.model = Path(root), actor, task, model
        self.token_hash = hashlib.sha256(token.encode()).digest()
        self.journal, self.upstream, self.guard = journal, upstream, guard
        self.expires, self.clock = expires, clock
        self.meter_factory, self.upstream_meter = meter_factory, upstream_meter
        self.cipher = AESGCM(encryption_key)
        self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.path = self.root / 'gemini-cli-requests.sqlite3'
        self.lock = _session_lock(self.path.resolve())
        with self.connection() as c:
            c.execute('CREATE TABLE IF NOT EXISTS cli_sessions (task TEXT PRIMARY KEY, actor TEXT NOT NULL, model TEXT NOT NULL)')
            c.execute('INSERT OR IGNORE INTO cli_sessions VALUES(?,?,?)', (task, actor, model))
            if c.execute('SELECT actor,model FROM cli_sessions WHERE task=?', (task,)).fetchone() != (actor,model):
                raise PermissionError('SESSION_BINDING_CHANGED')
            c.execute('CREATE TABLE IF NOT EXISTS cli_requests (task TEXT, digest TEXT, attempt TEXT NOT NULL, state TEXT NOT NULL, result BLOB, PRIMARY KEY(task,digest))')
        self.path.chmod(0o600)

    def connection(self):
        return sqlite3.connect(self.path, timeout=10)

    def authorize(self, token):
        if not hmac.compare_digest(hashlib.sha256(token.encode()).digest(), self.token_hash):
            raise PermissionError('INVALID_SESSION')
        if self.clock() >= self.expires or (self.root / 'revoked').exists():
            raise PermissionError('SESSION_EXPIRED_OR_REVOKED')
        self.guard()

    def generate(self, body):
        body = clean_request(body)
        digest = hashlib.sha256(canonical(body)).hexdigest()
        # One writer per session. A replay of a completed request reads the saved
        # response; in-flight/unknown attempts can never dispatch a second time.
        if not self.lock.acquire(blocking=False):
            raise UsageError('REQUEST_IN_PROGRESS')
        # The file lock also covers other worker processes and is released by the
        # OS if a worker dies, so a stale pending row is reported as unconfirmed.
        holder = open(self.root / 'gemini-cli-requests.lock', 'a')
        try:
            fcntl.flock(holder, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            holder.close()
            self.lock.release()
            raise UsageError('REQUEST_IN_PROGRESS') from None
        meter = None
        try:
            with self.connection() as c:
                old = c.execute('SELECT state,result FROM cli_requests WHERE task=? AND digest=?', (self.task, digest)).fetchone()
                if old:
                    if old[0] != 'complete':
                        raise UsageError('MODEL_UNCONFIRMED_NO_REPLAY')
                    data = old[1]
                    return json.loads(self.cipher.decrypt(data[:12], data[12:], (self.task + digest).encode()))
            meter = self.meter_factory() if self.meter_factory else MeteredCall(self.journal, 'personal', self.actor, task=self.task,
                                purpose='dialogue', model='google/' + self.model,
                                before_dispatch=self.guard)
            with self.connection() as c:
                inserted = c.execute('INSERT OR IGNORE INTO cli_requests VALUES(?,?,?,?,NULL)',
                                     (self.task, digest, meter.identity, 'pending')).rowcount
            if not inserted:
                # Another process claimed the same request first. Never dispatch twice.
                raise UsageError('REQUEST_IN_PROGRESS')
            try:
                meter.reserve(body, body['generationConfig']['maxOutputTokens'])
            except Exception:
                # Proven no dispatch: a later explicit submission may retry once
                # entitlement is restored. No provider request has happened.
                with self.connection() as c:
                    c.execute('DELETE FROM cli_requests WHERE task=? AND digest=?', (self.task, digest))
                raise
            if self.clock() >= self.expires or (self.root / 'revoked').exists():
                raise PermissionError('SESSION_EXPIRED_OR_REVOKED')
            try:
                if self.upstream_meter:
                    raw = self.upstream_meter(meter, body)
                else:
                    meter.dispatch()
                    raw = self.upstream(self.model, body)
            except UpstreamRejected:
                # Proven no generation: release the hold and allow a later
                # explicit submission, exactly like a failed reservation.
                meter.dispatched = False
                meter.finish()
                with self.connection() as c:
                    c.execute('DELETE FROM cli_requests WHERE task=? AND digest=?', (self.task, digest))
                raise
            usage = native_usage(raw)
            # Settle even if the client disconnected or the session was revoked
            # while the provider was working. Never infer cost from model prose.
            meter.finish(usage)
            encoded = canonical(raw)
            if len(encoded) > 1048576:
                raise ValueError('RESPONSE_TOO_LARGE')
            nonce = os.urandom(12)
            encrypted = nonce + self.cipher.encrypt(nonce, encoded, (self.task + digest).encode())
            with self.connection() as c:
                c.execute("UPDATE cli_requests SET state='complete',result=? WHERE task=? AND digest=?", (encrypted, self.task, digest))
            return raw
        finally:
            try:
                if meter:
                    meter.finish()  # Unknown provider outcomes retain the existing hold.
            finally:
                holder.close()
                self.lock.release()


def create_app(session):
    app = Flask(__name__)
    app.config['MAX_CONTENT_LENGTH'] = MAX_BODY

    @app.before_request
    def authenticate():
        if request.headers.get('Origin') or request.headers.get('Cookie'):
            raise PermissionError('BROWSER_ACCESS_DISABLED')
        if set(request.args) - {'alt'} or request.args.get('alt', 'sse') != 'sse':
            raise ValueError('INVALID_QUERY')
        key = request.headers.get('x-goog-api-key', '')
        session.authorize(key)

    @app.errorhandler(Exception)
    def failed(exc):
        app.logger.warning('Gemini edge error %s at %s', type(exc).__name__,
                           [(Path(f.filename).name, f.lineno, f.name) for f in traceback.extract_tb(exc.__traceback__)])
        code = 401 if isinstance(exc, PermissionError) else 429 if isinstance(exc, UsageError) else 400 if isinstance(exc, ValueError) else 503
        # No credentials, upstream response body or project content in errors.
        message = str(exc) if isinstance(exc, (PermissionError, UsageError, ValueError)) else 'GUDUU_MODEL_UNAVAILABLE'
        return jsonify(error={'code': code, 'message': message, 'status': 'FAILED_PRECONDITION'}), code

    @app.after_request
    def private(response):
        response.headers['Cache-Control'] = 'no-store'
        return response

    @app.get('/v1beta/models/<model>')
    def model_info(model):
        if model != session.model:
            raise ValueError('MODEL_NOT_AUTHORIZED')
        return jsonify(name='models/' + model, displayName=model, inputTokenLimit=32768,
                       outputTokenLimit=MAX_OUTPUT, supportedGenerationMethods=['generateContent'])

    @app.post('/v1beta/models/<model>:<method>')
    def generate(model, method):
        if model != session.model or method not in ('generateContent', 'streamGenerateContent'):
            raise ValueError('MODEL_OR_METHOD_NOT_AUTHORIZED')
        raw = session.generate(request.get_json())
        if method == 'streamGenerateContent':
            # Deliberately buffered in this first isolated integration: response
            # is emitted only after its provider usage is settled and persisted.
            return Response(b'data: ' + canonical(raw) + b'\n\n', content_type='text/event-stream')
        return jsonify(raw)

    return app


def create_multi_app(sessions):
    """One authenticated edge, with a distinct session selected per capability."""
    from flask import g
    sessions = tuple(sessions)
    if not sessions or len({s.token_hash for s in sessions}) != len(sessions):
        raise ValueError('DUPLICATE_SESSION_CAPABILITY')
    class Router:
        def authorize(self, token):
            digest = hashlib.sha256(token.encode()).digest()
            selected = next((s for s in sessions if hmac.compare_digest(s.token_hash, digest)), None)
            if selected is None:
                raise PermissionError('INVALID_SESSION')
            selected.authorize(token)
            g.gemini_cli_session = selected
        @property
        def model(self):
            return g.gemini_cli_session.model
        def generate(self, body):
            return g.gemini_cli_session.generate(body)
    return create_app(Router())
