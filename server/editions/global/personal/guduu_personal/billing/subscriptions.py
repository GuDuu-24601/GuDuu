# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Self-hosted stand-in: this server has no official subscriptions or credits."""
import hashlib
import re
import uuid

from guduu_personal.billing.weekly_usage import UsageError


class Store:
    """Every ledger operation is refused; nothing is ever charged."""

    def __init__(self, *_args, **_kwargs):
        raise UsageError('BILLING_NOT_INCLUDED')


def confirmation_audit(request, entrypoint):
    headers = getattr(request, 'headers', {})
    trace = headers.get('X-GuDuu-Budget-Trace', '')
    if not isinstance(trace, str) or not re.fullmatch('[a-f0-9]{32}', trace):
        trace = uuid.uuid4().hex
    agent = headers.get('User-Agent', '')
    return {'entrypoint': entrypoint, 'trace': trace,
            'user_agent_sha256': hashlib.sha256(str(agent).encode()).hexdigest()}
