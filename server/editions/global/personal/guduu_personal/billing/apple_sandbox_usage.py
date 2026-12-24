# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Self-hosted stand-in: this server has no official App Store test credits."""
from guduu_personal.billing.weekly_usage import UsageError


def enabled(owner):
    return False


def journal(root, owner):
    raise UsageError('BILLING_NOT_INCLUDED')


def eligible_models(*_args, **_kwargs):
    return []
