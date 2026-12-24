# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Self-hosted stand-in: this server has no official App Store purchases."""
WEBHOOK = '/personal-ai/api/v1/billing/apple-notifications'
X_ALLOWANCE = {}


def configuration():
    return None


def enabled_for(cfg, owner):
    return False


def mount(host):
    """No purchase routes."""


class Receipts:
    def __init__(self, *_args):
        raise ValueError('BILLING_NOT_INCLUDED')
