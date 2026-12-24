# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Explicit operator entry. No import-time activation, polling or account switching."""
from contextlib import closing
from dataclasses import dataclass
import json
import os
import re
import sqlite3

from guduu_personal.accounts import ai_data_notice
from guduu_personal.billing import ceiling_migration, ledger_writer, step_billing
from guduu_personal.privacy import privacy_boundary
from platform_endpoint import approved_endpoint


@dataclass(frozen=True)
class Binding:
    owners: frozenset
    endpoint: str
    managed: bool = False


def enabled(host, actor):
    binding = getattr(host, 'read_executor', None)
    # Scope includes revoked accounts so their outstanding grants can be stopped.
    return (isinstance(binding, Binding) and type(actor) is str
            and bool(re.fullmatch('[0-9a-f]{64}', actor))
            and (binding.managed or actor in binding.owners))


def eligible(host, actor, account):
    if not enabled(host, actor) or not permitted(account):
        return False
    if not host.read_executor.managed:
        return True
    from guduu_personal.billing import apple_sandbox_usage, development_tokens
    from guduu_personal.billing.weekly_usage import UsageError
    try:
        return (host.node_mode.MODE == 'managed' and not apple_sandbox_usage.enabled(actor)
                and not development_tokens.enabled(host.ROOT, actor))
    except (UsageError, OSError, sqlite3.Error, ValueError):
        return False


def permitted(account):
    return (account.get('enabled') is True and account.get('source') == 'platform'
            and not account.get('ai_data_withdrawn') and ai_data_notice.accepted(account))


def preflight(service):
    if (os.getenv('PERSONAL_LEDGER_WRITER_REQUIRED') != '1'
            or os.getenv('PERSONAL_STRIPE_SANDBOX') == '1'
            or not service.WEEKLY_USAGE or not service.task_budget.enabled()
            or not service.stripe_billing.enabled()):
        raise RuntimeError('billing unavailable')
    config = service.PLATFORM_PATH
    if config.is_symlink() or config.stat().st_mode & 0o077:
        raise RuntimeError('unsafe gateway configuration')
    cfg = json.loads(config.read_text())
    endpoint = cfg.get('endpoint')
    if (not isinstance(cfg.get('secret'), str) or not re.fullmatch('[a-fA-F0-9]{64}', cfg['secret'])
            or not approved_endpoint(endpoint) or not endpoint.startswith('https://admin.guduu.co/')
            or cfg.get('receipt_evidence') is not True):
        raise RuntimeError('gateway unavailable')
    path = service.ROOT / 'subscriptions.sqlite3'
    if path.is_symlink():
        raise RuntimeError('unsafe ledger')
    with closing(sqlite3.connect(path.as_uri()+'?mode=ro', uri=True, timeout=2)) as db:
        db.execute('BEGIN')
        ledger_writer.bind(db, required=True)
        if ceiling_migration.status(db)[1] != 'active' or not step_billing.enabled(db):
            raise RuntimeError('active step ledger required')
    with service.database(readonly=True) as db:
        db.execute('SELECT actor,goal,thread,state,attempt,evidence,proof,updated FROM resident_tasks LIMIT 0')
        db.execute('SELECT actor,goal,id,enabled,document FROM personal_goal_grants LIMIT 0')
    return endpoint


def bind(service, owners):
    if type(owners) is not frozenset or not owners:
        raise RuntimeError('invalid executor scope')
    return _install(service, owners, managed=False)


def managed_app():
    """Explicit WSGI entry for eligible managed accounts. No HTTP enrollment."""
    import app
    if app.node_mode.MODE != 'managed':
        raise RuntimeError('managed service required')
    return _install(app, frozenset(), managed=True)


def _install(service, owners, *, managed):
    from guduu_personal.goals import goal_operations
    if (getattr(service, 'resident_chat_actor', None) is not None
            or getattr(service, 'read_executor', None) is not None
            or goal_operations.simulation(service) is not None
            or not all(type(a) is str and re.fullmatch('[0-9a-f]{64}', a) for a in owners)):
        raise RuntimeError('invalid executor scope')
    service.read_executor = Binding(owners, preflight(service), managed)
    return service.app


def pump(service):
    """One snapshot pass per approved account. Existing goal claims own concurrency."""
    from guduu_personal.goals import resident_tasks
    binding = service.read_executor
    if preflight(service) != binding.endpoint:
        raise RuntimeError('gateway changed')
    with service.database(readonly=True) as c:
        rows = c.execute("""SELECT r.actor,r.goal FROM resident_tasks r JOIN personal_goal_grants g
            ON g.actor=r.actor AND g.goal=r.goal WHERE r.state='waiting'
            ORDER BY r.updated,r.actor,r.goal""").fetchall()
    failures = 0
    for owner, goal in rows:
        if not enabled(service, owner):
            continue
        try:
            resident_tasks.advance(service, owner, goal)
        except Exception as exc:
            failures += 1
            print('read task stopped', type(exc).__name__, flush=True)
        finally:
            privacy_boundary.clear_scope()
    return failures


def from_roster(path):
    """Gunicorn factory for a future controlled rollout. Never selected by app:app."""
    import stat
    import app
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd) as stream:
        info = os.fstat(stream.fileno())
        if (not stat.S_ISREG(info.st_mode) or info.st_uid not in (0, os.geteuid())
                or info.st_mode & 0o077 or info.st_size > 1048576):
            raise RuntimeError('unsafe roster')
        owners = json.load(stream)
    if type(owners) is not list or any(type(a) is not str for a in owners) or len(set(owners)) != len(owners):
        raise RuntimeError('invalid roster')
    return app.create_multi_app(frozenset(owners))
