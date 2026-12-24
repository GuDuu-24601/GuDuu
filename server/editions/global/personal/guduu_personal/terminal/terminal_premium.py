# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Self-hosted stand-in: this server has no official terminal credits."""
def enabled():
    return False


def settings(host, actor, *_args, **_kwargs):
    raise host.Rejected('PLATFORM_DISABLED', 409)
