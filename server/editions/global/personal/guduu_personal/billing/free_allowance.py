# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Self-hosted stand-in: this server has no official free credits."""
from guduu_personal.billing import free_policy
from guduu_personal.billing.weekly_usage import UsageError

ERRORS = frozenset()
PURPOSES = frozenset()
OUTPUT_LIMIT = 1024
TASK_LIMIT = 0


def enabled():
    return False


def isolated_source(root, owner):
    return False


def is_free(root, owner):
    return False


def primary_budget(root, owner):
    return False


class _Unmetered:
    """Requests use the owner's own model key, so there is no quote to approve."""

    def prepare_task(self, *_args, **_kwargs):
        return None


def ledger(root, owner):
    return _Unmetered()


def wallet(root, owner):
    raise UsageError('BILLING_NOT_INCLUDED')


def projection(root, owner):
    return None
