# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Self-hosted stand-in: this server has no official daily credits."""
from guduu_personal.billing.weekly_usage import UsageError


def enabled(root):
    return False


def initialize(root, owner, initial):
    raise UsageError('BILLING_NOT_INCLUDED')


def claim(*_args, **_kwargs):
    raise UsageError('BILLING_NOT_INCLUDED')
