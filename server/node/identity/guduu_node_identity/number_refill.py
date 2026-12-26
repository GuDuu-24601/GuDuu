# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Self-hosted node: keep enough GuDuu numbers by asking GuDuu's number service for blocks.

Runs beside the identity service with the same database identity. When no block is
installed yet, or 80% of the held numbers are taken, it asks for the next block, checks
that GuDuu's pinned authority signed it and installs it with the people directory.
Accounts created while the service cannot be reached keep working and get a number once
a block arrives. Only counts leave the node; the status file holds no personal data.

Configuration (numbers.json): service, authority (hex key), node, node_key_path,
database_url_path and status_path.
"""
import argparse
import json
import os
import time
from pathlib import Path

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from sqlalchemy import func, inspect, select

from . import number_pool, people
from . import number_inbox
from .number_service import request_block, request_orders, send_receipt, valid_node

REFILL_AT = 0.8
CHECK_SECONDS = 60
# After a refusal or an unreachable service, wait longer each time, up to 15 minutes. A new
# install often asks before its own certificate is ready, so the first retries come quickly.
BACKOFF_SECONDS = 900
# Adjustment orders (number_inbox) are collected, and answers sent, this often.
ORDER_SECONDS = 900


def retry_delay(failures):
    return min(BACKOFF_SECONDS, CHECK_SECONDS * 2 ** max(failures - 1, 0))


def create_node_key(path):
    """A new Ed25519 key for the node (raw 32 bytes, owner-only); returns the public key hex."""
    key = Ed25519PrivateKey.generate()
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        os.write(fd, key.private_bytes_raw())
    finally:
        os.close(fd)
    return key.public_key().public_bytes_raw().hex()


def installed_batches(engine):
    with engine.connect() as conn:
        if not inspect(conn).has_table(number_pool.batches.name):
            return 0
        return conn.execute(select(func.count()).select_from(number_pool.batches)).scalar_one()


def counts(engine):
    """(held, used): numbers installed on this node and those already given to accounts."""
    with engine.connect() as conn:
        if not inspect(conn).has_table(number_pool.pool.name):
            return 0, 0
        held = conn.execute(select(func.count()).select_from(number_pool.pool)).scalar_one()
        used = conn.execute(select(func.count()).select_from(number_pool.pool)
                            .where(number_pool.pool.c.owner.is_not(None))).scalar_one()
    return held, used


def refill(engine, config, ask=request_block, now=time.time):
    """One check; returns the status to report (no personal data)."""
    node, authority = config['node'], config['authority']
    if not valid_node(node) or not isinstance(authority, str) or len(authority) != 64:
        raise ValueError('Invalid number service configuration')
    held, used = counts(engine)
    status = {'held': held, 'used': used, 'checked_at': int(now()), 'error': None}
    if held and used < held * REFILL_AT:
        return status
    private_key = Path(config['node_key_path']).read_bytes()
    try:
        # The id follows what the node holds and how many batches it installed, so a retry after
        # a lost answer gets the same block, and a node whose numbers were taken back gets a new one.
        got = ask(config['service'], private_key, node, used, request_id='held-%d-b%d' % (held, installed_batches(engine)))
        if not isinstance(got, dict) or got.get('authority') != authority:
            raise ValueError('AUTHORITY_MISMATCH')
        number_pool.install_pool(engine, got['pool'], node, bytes.fromhex(authority))
    except InvalidSignature:
        status['error'] = 'INVALID_POOL'
        return status
    except ValueError as exc:
        status['error'] = str(exc) if str(exc).isupper() else 'INVALID_POOL'
        return status
    except (OSError, KeyError, TypeError):
        status['error'] = 'SERVICE_UNREACHABLE'
        return status
    # Directory tables and numbers for accounts created before the first block.
    people.install(engine)
    status['held'], status['used'] = counts(engine)
    return status


def orders(engine, config, status, ask=request_orders, send=send_receipt, now=time.time):
    """Collect GuDuu's adjustment orders for the administrator and send their answers.
    A failure here never stops the number supply; it is reported and tried again later."""
    try:
        status['orders_waiting'] = number_inbox.sync(engine, config, ask, send, int(now()))
        status['orders_error'] = None
    except ValueError as exc:
        status['orders_error'] = str(exc) if str(exc).isupper() else 'INVALID_ORDER'
    except (OSError, KeyError, TypeError):
        status['orders_error'] = 'SERVICE_UNREACHABLE'
    return status


def write_status(path, status):
    tmp = Path(path).with_name(Path(path).name + '.tmp')
    tmp.write_text(json.dumps(status) + '\n')
    os.replace(tmp, path)


def main(argv=None):
    parser = argparse.ArgumentParser(description='Keep this node supplied with GuDuu numbers')
    parser.add_argument('--config', required=True)
    parser.add_argument('--once', action='store_true')
    args = parser.parse_args(argv)
    config = json.loads(Path(args.config).read_text())
    from .serve import engine_from_config
    engine = engine_from_config({'database_url_path': config['database_url_path']})
    failures, collected, last = 0, 0, {}
    while True:
        status = refill(engine, config)
        # Every 15 minutes; sooner while the last collection failed (a new server is not known
        # to GuDuu until its first block) or an answer waits to be sent.
        if time.time() - collected >= ORDER_SECONDS or args.once or last.get('orders_error') or number_inbox.unsent(engine):
            last = orders(engine, config, {})
            collected = time.time()
        status.update(last)
        write_status(config['status_path'], status)
        if args.once:
            return 0 if status['error'] is None else 1
        failures = failures + 1 if status['error'] else 0
        time.sleep(retry_delay(failures) if failures else CHECK_SECONDS)


if __name__ == '__main__':
    raise SystemExit(main())
