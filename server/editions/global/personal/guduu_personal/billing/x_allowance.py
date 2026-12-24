# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Self-hosted stand-in: this server has no official X reading allowance."""
def status(store, owner):
    raise ValueError('BILLING_NOT_INCLUDED')


def reserve(store, owner, request_id, count, *, member_active):
    raise ValueError('BILLING_NOT_INCLUDED')


def settle(store, owner, request_id, used):
    raise ValueError('BILLING_NOT_INCLUDED')
