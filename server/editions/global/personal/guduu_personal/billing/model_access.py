# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Self-hosted stand-in: this server has no official model plans."""
from guduu_personal.billing.weekly_usage import UsageError


def enabled():
    return False


def pool(model):
    return 'general'


def consent(account):
    from guduu_personal.accounts import ai_data_notice
    return ai_data_notice.accepted(account)


def claims(account, *, subscriber=False):
    return {}


def authorize(account, model, mode, *, subscriber=False):
    raise UsageError('MODEL_PREMIUM_UNAVAILABLE')


def journal(root, actor, category, model=None):
    raise UsageError('BILLING_NOT_INCLUDED')


def projection(root, actor, account, general):
    return None


def guard(host, actor, expected_revision, model, mode, *, subscriber=False, funding=None):
    raise UsageError('MODEL_PREMIUM_UNAVAILABLE')


def eligible(*_args, **_kwargs):
    return []


def preference_models(host, actor, body):
    return None


def update_preferences(host, c, actor, a, body, models=None):
    raise host.Rejected('MODEL_PREMIUM_UNAVAILABLE', 409)
