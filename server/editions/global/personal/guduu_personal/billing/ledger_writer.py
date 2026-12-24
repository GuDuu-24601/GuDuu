# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Self-hosted stand-in: this server has no official credit ledger."""
from guduu_personal.billing.weekly_usage import UsageError


def bind(db, required=False):
    raise UsageError('BILLING_NOT_INCLUDED')
