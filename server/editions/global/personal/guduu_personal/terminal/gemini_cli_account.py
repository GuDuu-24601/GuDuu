# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Authenticated terminal inference using the existing account funding path.

No synthetic allowance, separate wallet, Google key or client-supplied owner.
Each terminal has an independent encrypted recovery namespace.

Distinct errors for gemini_cli_generate (all 409 unless noted):
- REQUEST_IN_PROGRESS: the same terminal session is already generating;
  wait for that result instead of resubmitting.
- MODEL_UNCONFIRMED_NO_REPLAY: an earlier identical request has an uncertain
  outcome. It is never dispatched again; usage is reconciled from its hold.
- SESSION_BINDING_CHANGED: the terminal session is bound to another model.
- MODEL_REQUEST_REJECTED (502): the platform refused the request before any
  provider dispatch (authentication rejected). No usage was charged; a new
  explicit submission may be made.
"""
from guduu_personal.accounts import dispatch_policy
import hashlib
import hmac
import os
import re
import stat
import time
import uuid
import httpx
from guduu_personal.terminal.gemini_cli_service import Session, MODELS, UpstreamRejected, clean_request
from guduu_personal.billing.weekly_usage import UsageError

TERMINALS = frozenset(('main-ai', 'primary', 'terminal-2', 'terminal-3', 'terminal-4'))
# Platform authentication rejects the signed request before any provider call.
PRE_DISPATCH_REJECTIONS = frozenset((401, 403))
SESSION_CONFLICTS = frozenset(('REQUEST_IN_PROGRESS', 'MODEL_UNCONFIRMED_NO_REPLAY'))


# Operator enablement on the read-only platform mount, for runtimes whose container
# configuration cannot change (an enrolled replacement keeps its exact Env).
# Root-owned, not group/world-writable, exactly b'v1\n'. It enables the account
# adapter together with its reviewed native-payload privacy adapter.
OPERATOR_POLICY = '/platform/personal-gemini-cli-v1'


def _operator_policy(path):
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except FileNotFoundError:
        return False
    except OSError:
        return None
    with os.fdopen(fd, 'rb') as policy:
        info = os.fstat(policy.fileno())
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != 0
                or info.st_mode & 0o022 or policy.read(4) != b'v1\n'):
            return None
    return True


# Read once per process, like the privacy policy: removing the file does not
# change a running worker. None means present but invalid, which fails closed.
OPERATOR_ENABLED = _operator_policy(OPERATOR_POLICY)


def _enabled(name):
    if OPERATOR_ENABLED is None:
        return None
    return OPERATOR_ENABLED or os.environ.get(name) == '1'


def available(host, actor):
    metered = host.metering_available(actor, 'cli') if hasattr(host, 'metering_available') else dispatch_policy.permits(host, 'cli')
    enabled = _enabled('PERSONAL_GEMINI_CLI')
    if enabled is None:
        raise host.Rejected('GEMINI_CLI_CONFIGURATION_INVALID', 409)
    if not enabled or not metered:
        raise host.Rejected('GEMINI_CLI_UNAVAILABLE', 409)
    # The old native payload must never bypass a node's newer privacy policy.
    # A reviewed native-payload admission adapter is required before enabling it.
    try:
        from guduu_personal.privacy import privacy_boundary
    except ModuleNotFoundError as error:
        if error.name != 'privacy_boundary':
            raise
    else:
        if privacy_boundary.required() and not _enabled('PERSONAL_GEMINI_REVIEW_V1'):
            raise host.Rejected('GEMINI_CLI_PRIVACY_ADAPTER_REQUIRED', 409)


def state(host, actor, body):
    """Read account and catalog metadata; never load chat history or reserve usage."""
    available(host, actor)
    if body != {'action': 'gemini_cli_state', 'revision': ''}:
        raise host.Rejected('INVALID_REQUEST')
    with host.database() as c:
        current = host.account(c, actor)
    if host.identify() != actor:
        raise host.Rejected('LOGIN_REQUIRED', 401)
    if not current['enabled']:
        raise host.Rejected('CHANGED', 409)
    rows = host.platform_request(host.platform_settings(actor, uuid.uuid4().hex, current), '/models')['models']
    if not any(row.get('model') == 'google/gemini-3.8-flash' and row.get('pool') == 'general' for row in rows):
        raise host.Rejected('MODEL_UNAVAILABLE', 409)
    return {'revision': current['revision']}


def generate(host, actor, body):
    available(host, actor)
    if set(body) - {'review'} != {'action', 'revision', 'terminal', 'session', 'model', 'request'}:
        raise host.Rejected('INVALID_REQUEST')
    if body['terminal'] not in TERMINALS or type(body['session']) is not str or not re.fullmatch('[a-f0-9]{32}', body['session']) or body['model'] not in MODELS:
        raise host.Rejected('INVALID_REQUEST')
    native = clean_request(body['request'])
    def guard():
        if host.identify() != actor:
            raise host.Rejected('LOGIN_REQUIRED', 401)
        with host.database() as c:
            current = host.account(c, actor)
        if not current['enabled'] or current['revision'] != body['revision']:
            raise host.Rejected('CHANGED', 409)
    guard()
    with host.database() as c:
        account = host.account(c, actor)
    # Resolve through the same platform catalog as the existing engine. The
    # client names a Gemini model, never an endpoint, credential or funding pool.
    request_id = uuid.uuid4().hex
    rows = host.platform_request(host.platform_settings(actor, request_id, account), '/models')['models']
    row = next((r for r in rows if r['model'] == 'google/' + body['model'] and r.get('pool') == 'general'), None)
    if row is None:
        raise host.Rejected('MODEL_UNAVAILABLE', 409)
    task = hashlib.sha256((body['terminal'] + ':' + body['session']).encode()).hexdigest()[:32]
    settings = host.model_settings(actor, account, request_id, task=task, purpose='dialogue',
        terminal_model=row['id'], input_bound=len(str(native).encode()) + 4096)
    if settings.get('_selection', {}).get('actual_model') != row['model'] or '_meter' not in settings:
        raise host.Rejected('MODEL_FUNDING_MISMATCH', 409)
    meter = settings['_meter']
    approval = None
    try:
        from guduu_personal.privacy import privacy_boundary
    except ModuleNotFoundError as error:
        if error.name != 'privacy_boundary':
            raise
    else:
        if privacy_boundary.required():
            from guduu_personal.terminal.gemini_cli_review import admit
            pending, admitted = admit(host, actor, account, body, native,
                                      settings['endpoint'], row['model'])
            if pending is not None:
                return pending
            native, approval = admitted
            # The reviewed payload is already normalized. Do not mutate it after
            # confirmation, including output limits or function-call structure.
            if clean_request(native) != native:
                raise host.Rejected('GEMINI_REVIEW_CHANGED', 409)
    def upstream(active_meter, payload):
        key = active_meter.dispatch_key() or settings['key']
        guard()
        if approval is not None:
            from guduu_personal.privacy import privacy_pairing
            with host.database() as connection:
                privacy_pairing.check_current(host, connection, actor, approval)
        active_meter.dispatch()
        # Never retry an uncertain POST. The session journal retains its hold.
        with httpx.Client(timeout=200, trust_env=False, follow_redirects=False) as http:
            with http.stream('POST', settings['endpoint'] + '/chat/completions',
                    headers={'Authorization': 'Bearer ' + key},
                    json={'model': settings['model'], 'native_gemini': True, 'request': payload}) as response:
                data = bytearray()
                for chunk in response.iter_bytes():
                    data.extend(chunk)
                    if len(data) > 1048576:
                        raise ValueError('RESPONSE_TOO_LARGE')
                if response.status_code in PRE_DISPATCH_REJECTIONS:
                    raise UpstreamRejected('MODEL_REQUEST_REJECTED')
                if response.status_code != 200:
                    # Uncertain: the provider may have produced (and billed) output.
                    raise RuntimeError('GUDUU_MODEL_UNAVAILABLE')
                import json
                return json.loads(data)
    token = hmac.new(host.KEY, ('gemini-cli:' + actor + ':' + task).encode(), hashlib.sha256).hexdigest()
    try:
        session = Session(root=host.ROOT / 'gemini-cli' / actor / task, token=token, actor=actor,
            task=task, model=body['model'], journal=meter.journal, upstream=None, guard=guard,
            expires=time.time() + 240, encryption_key=host.KEY,
            meter_factory=lambda: meter, upstream_meter=upstream)
        return session.generate(native)
    except UsageError as error:
        if str(error) in SESSION_CONFLICTS:
            raise host.Rejected(str(error), 409) from None
        raise
    except PermissionError as error:
        if str(error) == 'SESSION_BINDING_CHANGED':
            raise host.Rejected('SESSION_BINDING_CHANGED', 409) from None
        raise
    except UpstreamRejected:
        raise host.Rejected('MODEL_REQUEST_REJECTED', 502) from None
