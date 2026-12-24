# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Self-hosted stand-in: this server has no official payments."""
from guduu_personal.billing.subscriptions import Store

WEBHOOK = '/personal-ai/api/v1/billing/stripe-webhook'


def enabled():
    return False


def subscriptions_enabled():
    return False


def store(root):
    return Store(root / 'subscriptions.sqlite3')


def mount(host):
    """No payment routes."""


def projection(root, owner):
    return None


def handle(host, actor, body):
    raise host.Rejected('MODEL_CHECKOUT_UNAVAILABLE', 409)
