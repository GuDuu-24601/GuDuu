# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Self-hosted stand-in: this server has no official usage console."""
PATH = '/personal-ai/internal/usage/v1'


def mount(*_args, **_kwargs):
    """No usage administration routes."""
