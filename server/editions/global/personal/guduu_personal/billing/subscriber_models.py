# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Self-hosted stand-in: this server has no official model plans."""
RESPONSE_TIMEOUT = 180


def reserved(model):
    return False


def entitled(root, owner):
    return False


def choose(rows, *_args, **_kwargs):
    return None
