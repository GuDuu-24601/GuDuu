# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Self-hosted stand-in: this server has no official finance console."""
PATH = '/personal-ai/internal/account-finance/v1'


def mount(app, root, config_path, owner_for_address):
    """No finance routes."""
