# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Operator-selected release scope. Never grants account, billing or privacy rights.

Unset/development preserves existing deployments. The reviewed personal-v1 profile
is explicit; invalid profiles/manifests fail closed. Never accept a profile from
an HTTP body, account document, model response or native surface.
"""
from contextlib import contextmanager
from contextvars import ContextVar
from functools import lru_cache
from pathlib import Path
import copy
import json
import os

_override = ContextVar('launch_profile_override', default=None)
_options = ContextVar('launch_options_override', default=None)
ROOT = Path(__file__).resolve().parents[2] / 'launch'
ERROR = 'CAPABILITY_NOT_RELEASED'
LISTS = ('capabilities', 'actions', 'feature_commands', 'features', 'goal_operations', 'connectors', 'services', 'dialogue_tools', 'native_actions')
# Google is one sign-in with separate permissions, so each use is released by itself.
GOOGLE_READS = {'gmail': 'gmail.read', 'youtube': 'youtube.read', 'calendar': 'calendar.read', 'drive': 'drive.read'}


def profile():
    value = _override.get()
    if value is None:
        value = os.environ.get('PERSONAL_LAUNCH_PROFILE', 'development')
    if value not in ('development', 'personal-v1'):
        raise RuntimeError('LAUNCH_PROFILE_INVALID')
    return value


def options():
    """Reviewed optional services the operator turned on; unknown names stop startup."""
    value = _options.get()
    if value is None:
        value = os.environ.get('PERSONAL_LAUNCH_OPTIONS', '')
        value = tuple(v.strip() for v in value.split(',')) if value.strip() else ()
    if any(not v for v in value) or len(value) != len(set(value)):
        raise RuntimeError('LAUNCH_OPTIONS_INVALID')
    return tuple(sorted(value))


@lru_cache(maxsize=8)
def _load(name, selected=()):
    data = json.loads((ROOT / (name + '.json')).read_text())
    if data.get('version') != 1 or data.get('profile') != name:
        raise RuntimeError('LAUNCH_MANIFEST_INVALID')
    for key in LISTS:
        values = data.get(key)
        if type(values) is not list or any(type(v) is not str or not v or '*' in v for v in values) or len(values) != len(set(values)):
            raise RuntimeError('LAUNCH_MANIFEST_INVALID')
    if any(type(data.get(k)) is not bool for k in ('stripe_routes', 'finance_admin_routes')) or type(data.get('capability_overrides')) is not dict:
        raise RuntimeError('LAUNCH_MANIFEST_INVALID')
    optional = data.pop('options', {})
    if type(optional) is not dict:
        raise RuntimeError('LAUNCH_MANIFEST_INVALID')
    for identifier in selected:
        if identifier not in optional:
            raise RuntimeError('LAUNCH_OPTIONS_INVALID')
        extra = optional[identifier]
        if (type(extra) is not dict or set(extra) - {*LISTS, 'capability_overrides'}
                or type(extra.get('capability_overrides', {})) is not dict):
            raise RuntimeError('LAUNCH_MANIFEST_INVALID')
        for key in LISTS:
            values = extra.get(key, [])
            if type(values) is not list or any(type(v) is not str or not v or '*' in v for v in values):
                raise RuntimeError('LAUNCH_MANIFEST_INVALID')
            data[key] = list(dict.fromkeys([*data[key], *values]))
        data['capability_overrides'] = {**data['capability_overrides'], **extra.get('capability_overrides', {})}
    data['options'] = list(selected)
    return data


def policy():
    name = profile()
    if name == 'development':
        return None
    return _load(name, options())


@contextmanager
def using(name, options=None):
    token, chosen = _override.set(name), _options.set(options)
    try:
        policy()
        yield
    finally:
        _options.reset(chosen)
        _override.reset(token)


def allowed(kind, identifier):
    data = policy()
    return data is None or (type(identifier) is str and identifier in data[kind])


def service_allowed(service):
    """True when reading this connector service is part of the release."""
    if service in GOOGLE_READS:
        return allowed('connectors', 'google') and allowed('services', GOOGLE_READS[service])
    return allowed('connectors', service)


def require(kind, identifier):
    if not allowed(kind, identifier):
        raise ValueError(ERROR)


def stripe_enabled():
    data = policy()
    return data is None or data['stripe_routes']


def guard_action(host, body):
    if policy() is None:
        return
    if type(body) is not dict or not allowed('actions', body.get('action')):
        raise host.Rejected(ERROR, 403)
    if body['action'] == 'feature_card_apply':
        command = body.get('command')
        if type(command) is not dict or not allowed('feature_commands', command.get('operation')):
            raise host.Rejected(ERROR, 403)
    if body['action'] == 'feature_card_state' and not allowed('features', body.get('feature')):
        raise host.Rejected(ERROR, 403)


def filter_items(items):
    data = policy()
    if data is None:
        return items
    result = []
    for item in items:
        if not allowed('capabilities', item['id']):
            continue
        item = copy.deepcopy(item)
        item['actions'] = [a for a in item.get('actions', []) if allowed('actions', a)]
        item.update(data['capability_overrides'].get(item['id'], {}))
        item['release_enabled'] = True
        result.append(item)
    return result


def unavailable(identifier):
    return {'id': identifier, 'state': 'not_released', 'reason': ERROR,
            'release_enabled': False, 'execution': 'unavailable', 'actions': [],
            'purpose': 'Not included in this release', 'entry': '', 'cost': 'none',
            'limits': 'No execution or authorization offered for this release',
            'verification': 'Operator release policy'}


def summary():
    data = policy()
    return {'profile': profile(), 'options': list(data['options']) if data else None,
            'capabilities': list(data['capabilities']) if data else None}


def finance_admin_enabled():
    data = policy()
    return data is None or data['finance_admin_routes']


def goal_blocked(goal):
    """A retained goal is paused as a whole while any unfinished scope is absent."""
    if policy() is None or goal.get('status') not in ('active', 'planned', 'blocked'):
        return False
    task = goal.get('connection_task') or {}
    if task and task.get('state') != 'completed':
        if not service_allowed(task.get('service')):
            return True
    return any(not step.get('completed') and isinstance(step.get('operation'), dict)
               and not allowed('goal_operations', step['operation'].get('name'))
               for step in goal.get('milestones', []))


def goal_status():
    return {'state': 'blocked', 'reason': 'capability_not_released'}
