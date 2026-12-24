# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Request-local, payload-free diagnostics for the development chat process."""
import json
import sqlite3
import time
import uuid
from contextlib import contextmanager
from pathlib import Path

from flask import g, has_request_context, request


def elapsed(start):
    return int((time.monotonic() - start) * 1000)


def add(key, start):
    if has_request_context() and hasattr(g, 'health'):
        g.health[key] = g.health.get(key, 0) + elapsed(start)


def install(service):
    app = service.app

    @app.before_request
    def start():
        g.started = time.monotonic()
        g.health = dict(request_id=uuid.uuid4().hex, method=request.method)

    # Install before Origin checks, without changing their enforcement order.
    hooks = app.before_request_funcs[None]
    hooks.remove(start)
    hooks.insert(0, start)

    def timed(fn, key):
        def measure(*args, **kwargs):
            start = time.monotonic()
            try:
                return fn(*args, **kwargs)
            finally:
                add(key, start)
        return measure

    service.snapshot = timed(service.snapshot, 'snapshot_ms')
    service.identify = timed(service.identify, 'auth_ms')
    database = service.database

    @contextmanager
    def measured(**options):
        waiting = time.monotonic()
        acquired = None
        try:
            with database(**options) as db:
                acquired = time.monotonic()
                add('acquire_ms', waiting)
                yield db
        finally:
            if acquired is None:
                add('acquire_ms', waiting)
            elif not options.get('readonly'):
                add('deferred_ms' if options.get('deferred') else 'write_ms', acquired)

    service.database = measured

    @app.errorhandler(Exception)
    def failed(error):
        if hasattr(g, 'health'):
            frames = []
            tb = error.__traceback__
            while tb:
                code = tb.tb_frame.f_code
                frames.append([Path(code.co_filename).name, code.co_name, tb.tb_lineno])
                tb = tb.tb_next
            g.health.update(error=type(error).__name__, frames=frames[-12:])
            if isinstance(error, sqlite3.Error):
                g.health['sqlite'] = getattr(error, 'sqlite_errorname', 'unknown')
        response = service.failure(error)
        if (request.method == 'GET' and isinstance(error, sqlite3.Error)
                and getattr(error, 'sqlite_errorcode', 0) & 255 in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED)):
            response = app.make_response(response)
            response.headers['Retry-After'] = '2'
        return response

    @app.after_request
    def finish(response):
        if hasattr(g, 'health'):
            response.headers['X-GuDuu-Request-ID'] = g.health['request_id']
            from guduu_personal.chat import contract
            if request.path == '/personal-ai/api/v1/chat':
                g.health.update(contract.labels(request))
                if response.status_code == 403:
                    g.health.setdefault('denial', 'permission')
            g.health.update(status=response.status_code, total_ms=elapsed(g.started))
            if response.status_code != 401:
                print('chat_health', json.dumps(g.health, separators=(',', ':')), flush=True)
        return response
