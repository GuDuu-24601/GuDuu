# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Bounded, payload-free diagnostics for approved resident reads only."""
from contextvars import ContextVar, copy_context
import queue
import sqlite3
import threading
import time

DEADLINE = 25.0
_current = ContextVar('resident_read', default=None)
_lock = threading.Lock()
_active = set()
_CODES = {
    'CAPABILITY_CHANGED': 'scope_changed', 'CONNECTION_REQUIRED': 'connection',
    'ACCOUNT_DISABLED': 'connection', 'APPROVAL_CHANGED': 'scope_changed',
    'approval_changed': 'scope_changed', 'GOAL_CONNECTOR_REVIEW_REQUIRED': 'review_required',
    'INPUT_PERMISSION_CHANGED': 'scope_changed', 'INPUT_RESULT_CHANGED': 'scope_changed',
    'incomplete': 'incomplete', 'operation_unconfirmed': 'unconfirmed',
}
HINTS = {
    'scope_changed': '授權或來源已變化，請檢查連接並重新制定計劃。',
    'connection': '請檢查連接和授權有效期。',
    'review_required': '請先完成本地隱私核驗。',
    'access_denied': '請檢查帳號權限和倉庫授權。',
    'rate_limit': '服務限流，請等待額度恢復。',
    'upstream': '來源服務暫時異常。',
    'database_busy': '本地數據庫正忙。',
    'incomplete': '來源未返回完整清單，無法核驗數量。',
    'invalid_response': '來源返回的數據格式異常。',
    'oversize': '來源響應超過安全大小限制。',
    'deadline': '讀取超時，遲到的結果不會用於交付。',
    'connect_timeout': '連接來源超時。',
    'read_timeout': '等待來源響應超時。',
    'network': '網絡連接異常。',
    'busy': '先前的讀取尚未退出。',
    'interrupted': '讀取發生中斷，沒有收到可核驗的回執。',
}


def current():
    return _current.get()


def stage(value):
    trace = current()
    if trace:
        trace.check()
        trace.stage = value


def failure(exc):
    trace = current()
    if not trace or trace.error:
        return
    if isinstance(exc, sqlite3.OperationalError):
        code = getattr(exc, 'sqlite_errorcode', 0) & 255
        trace.error = 'database_busy' if code in (5, 6) else 'database'
    elif isinstance(exc, TimeoutError):
        trace.error = 'deadline'
    elif isinstance(exc, ValueError):
        trace.error = _CODES.get(str(exc), 'invalid_response')
    else:
        trace.error = 'unconfirmed'


class Trace:
    def __init__(self):
        self.start = time.monotonic()
        self.end = self.start + DEADLINE
        self.stage = 'approval'
        self.calls = 0
        self.http = 0
        self.error = ''

    def check(self):
        left = self.end - time.monotonic()
        if left <= 0:
            self.error = 'deadline'
            raise TimeoutError
        return left

    def request(self, request):
        left = self.check()
        limits = request.extensions.get('timeout', {})
        request.extensions['timeout'] = {
            kind: min(limits.get(kind) or cap, cap, left)
            for kind, cap in [('connect', 5.), ('read', 12.), ('write', 5.), ('pool', 2.)]}
        self.calls += 1
        self.http = 0

    def response(self, response):
        self.http = response.status_code
        if self.http == 429 or (self.http == 403 and (
                response.headers.get('x-ratelimit-remaining') == '0' or 'retry-after' in response.headers)):
            self.error = 'rate_limit'
        elif self.http == 401:
            self.error = 'connection'
        elif self.http == 403:
            self.error = 'access_denied'
        elif self.http >= 500:
            self.error = 'upstream'
        elif self.http >= 400:
            self.error = 'http_error'

    def finish(self, result):
        if result.get('status') != 'ready':
            reason = self.error or _CODES.get(result.get('reason'), 'unconfirmed')
            result = dict(status='uncertain' if result.get('status') == 'uncertain' or reason == 'deadline'
                          else 'unavailable', reason=reason)
        result['diagnostic'] = dict(stage=self.stage, requests=self.calls, http=self.http,
                                    elapsed_ms=int(1000*(time.monotonic()-self.start)))
        return result


def running(key):
    with _lock:
        return key in _active


def bounded(key, action):
    """Stop waiting even if DNS or a transport ignores its own timeout.

    The child can neither persist a result nor start a model. Keep its slot
    until it exits. A late response cannot enter the settlement path.
    """
    trace = Trace()
    with _lock:
        if key in _active or len(_active) >= 4:
            trace.error = 'busy'
            return trace.finish({})
        _active.add(key)
    output = queue.Queue(maxsize=1)

    def run():
        token = _current.set(trace)
        try:
            trace.check()
            output.put(action())
        except Exception as exc:
            failure(exc)
            output.put({})
        finally:
            _current.reset(token)
            with _lock:
                _active.discard(key)

    try:
        threading.Thread(target=copy_context().run, args=(run,), daemon=True).start()
    except Exception:
        with _lock:
            _active.discard(key)
        raise
    try:
        result = output.get(timeout=trace.check())
        trace.check()
    except (queue.Empty, TimeoutError):
        trace.end = 0
        trace.error = 'deadline'
        result = dict(status='uncertain')
    return trace.finish(result)
