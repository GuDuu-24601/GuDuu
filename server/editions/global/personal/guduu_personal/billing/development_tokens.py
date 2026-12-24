# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Self-hosted stand-in: this server has no official development credits."""
from guduu_personal.billing.weekly_usage import UsageError


def enabled(root, owner):
    return False


class DevelopmentJournal:
    def __init__(self, *_args, **_kwargs):
        raise UsageError('BILLING_NOT_INCLUDED')
