# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Self-hosted stand-in: this server has no official free credits."""
from guduu_personal.billing.weekly_usage import UsageError


def current(*_args, **_kwargs):
    return {'enabled': False}


def administer(root, action, body):
    raise UsageError('BILLING_NOT_INCLUDED')
