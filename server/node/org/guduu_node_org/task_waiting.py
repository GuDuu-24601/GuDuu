# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Stable waiting checkpoints. Descriptive only; never grants retry authority."""
import uuid


def category(state, data):
    if data.get('terminal_stop_unknown') or (state == 'stopped' and data.get('terminal_stop_unknown') is not False):
        return 'receipt'
    if state == 'uncertain' or state == 'budget' and data.get('billing') == 'unknown':
        return 'receipt'
    if data.get('auth_wait'):
        return 'authentication'
    if state == 'budget' and data.get('budget_quote'):
        return 'budget'
    if state not in {'paused', 'waiting', 'budget'}:
        return None
    if (data.get('quality') or {}).get('stage') == 'blocked':
        return 'review'
    return data.get('wait_cause') or {'paused': 'authority', 'waiting': 'input', 'budget': 'window'}[state]


CONDITIONS = {
    'receipt': 'reconcile_original_receipt',
    'authentication': 'renew_same_grant_or_sign_in',
    'budget': 'confirm_current_quote',
    'window': 'explicit_new_grant',
    'authority': 'recheck_authority_and_context',
    'context': 'reduce_context_and_confirm',
    'input': 'provide_input_and_confirm',
    'review': 'review_unresolved_checks',
}


def checkpoint(data, previous, state, now):
    kind = category(state, data)
    if not kind:
        data.pop('waiting', None)
        data.pop('wait_cause', None)
        return
    prior = (previous or {}).get('waiting') or {}
    # Keep identity while the same blocking condition remains in effect.
    same = prior.get('kind') == kind and prior.get('reason') == data.get('reason', '')
    data['waiting'] = dict(id=prior['id'] if same else uuid.uuid4().hex,
        kind=kind, since=prior['since'] if same else now,
        expires_at=int(data['auth_wait']['until']) if data.get('auth_wait') else (prior.get('expires_at') if kind == 'authentication' else None),
        recovery=CONDITIONS[kind], reason=data.get('reason', ''), automatic_retry=False)


def projection(data, state):
    # Legacy records have no invented checkpoint identity or creation time.
    kind = category(state, data)
    if not kind:
        return None
    saved = data.get('waiting') or {}
    if saved.get('kind') == kind:
        return saved
    return dict(id=None, kind=kind, since=None, expires_at=None,
                recovery=CONDITIONS[kind], reason=data.get('reason', ''), automatic_retry=False)
