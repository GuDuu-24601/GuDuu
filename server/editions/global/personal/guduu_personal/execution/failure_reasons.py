# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Bounded failure categories for diagnostics. Never exception text, URLs or account data.

A category describes what was observed. It grants no retry and settles no charge.
"""
import asyncio

MODEL = frozenset({'MODEL_TIMEOUT', 'MODEL_CONNECTION_FAILED', 'MODEL_RATE_LIMITED', 'MODEL_AUTH_REJECTED',
                   'MODEL_REQUEST_REJECTED', 'MODEL_SERVICE_ERROR', 'MODEL_CANCELLED', 'MODEL_FUNDING_REFUSED',
                   'MODEL_PRIVACY_PAUSED', 'MODEL_ROUTE_REJECTED', 'MODEL_UNCLASSIFIED'})
TOOL = frozenset({'TOOL_UNKNOWN', 'TOOL_INVALID_ARGUMENTS', 'TOOL_LIMIT_REACHED', 'TOOL_REFUSED'})


def http(status):
    if type(status) is not int or status < 400:
        return None
    return {401: 'MODEL_AUTH_REJECTED', 403: 'MODEL_AUTH_REJECTED', 408: 'MODEL_TIMEOUT', 429: 'MODEL_RATE_LIMITED',
            504: 'MODEL_TIMEOUT'}.get(status, 'MODEL_SERVICE_ERROR' if status >= 500 else 'MODEL_REQUEST_REJECTED')


def model(exc):
    """The first recognizable cause in the chain; wrappers hide the useful one."""
    seen = set()
    while exc is not None and id(exc) not in seen:
        seen.add(id(exc))
        names = {c.__name__ for c in type(exc).__mro__}
        if isinstance(exc, (asyncio.CancelledError, KeyboardInterrupt)) or exc.args[:1] == ('STOPPED',):
            return 'MODEL_CANCELLED'
        if 'PrivacyPause' in names:
            return 'MODEL_PRIVACY_PAUSED'
        if names & {'UsageError', 'BudgetPause'}:
            return 'MODEL_FUNDING_REFUSED'
        if 'Rejected' in names:
            return 'MODEL_ROUTE_REJECTED'
        status = http(getattr(getattr(exc, 'response', None), 'status_code', None))
        if status:
            return status
        if isinstance(exc, TimeoutError) or names & {'TimeoutException', 'APITimeoutError'}:
            return 'MODEL_TIMEOUT'
        if isinstance(exc, ConnectionError) or names & {'TransportError', 'APIConnectionError'}:
            return 'MODEL_CONNECTION_FAILED'
        exc = exc.__cause__ or exc.__context__
    return 'MODEL_UNCLASSIFIED'


def tool(known, validated, exc=None):
    if not known:
        return 'TOOL_UNKNOWN'
    if not validated:
        return 'TOOL_INVALID_ARGUMENTS'
    return 'TOOL_LIMIT_REACHED' if 'limit' in str(exc or '').casefold() else 'TOOL_REFUSED'
