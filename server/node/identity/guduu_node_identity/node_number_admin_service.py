# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Number administration on an official node: the HQ console's private channel to this node.

It runs as its own small service next to the identity service, on a private-network port,
with the identity service's own database account. Requests are signed exactly like the HQ
number admin channel (see number_admin_service) but with their own domain, path and key.

Actions:
  person   {email | address}            who has which number on this node
  pool     {}                           how many numbers the pool holds, uses and keeps frozen; frees
                                        numbers whose 90 days are over
  install  {pool: envelope}             install a batch HQ signed for this node (a gift)
  rebind   {address, number, note}      give an account another number from the pool
  changes  {after}                      the record of number changes on this node

People also read their own number and its changes at GET /people/number with their own Matrix
bearer (Main AI uses this); nobody reads anyone else's there.

Chats and friends follow the account address, never the number, so a change keeps them.
The old number waits 90 days before anyone else can get it. Until then it carries a placeholder
owner in the pool, so even an identity service older than the freeze table never hands it out.
"""
import os
import re

from sqlalchemy import func, inspect, select

from .number_admin_service import signed_app
from .number_pool import changes, frozen, install_pool, pool, rebind, release_expired, settings
from .people import people
from .schema import email

PATH = '/internal/node-numbers-admin/v1'
DOMAIN = 'guduu-node-numbers-admin-v1'
READS = {'person', 'pool', 'changes'}
CHANGES = {'install', 'rebind'}
ADDRESS = re.compile(r'[A-Za-z0-9]{1,44}')
NUMBER = re.compile(r'[0-9]{5,12}')


def _note(actor, args):
    note = args.get('note')
    if type(note) is not str or not 1 <= len(note.strip()) <= 160:
        raise ValueError('REASON_REQUIRED')
    return '%s (%s)' % (note.strip(), actor)


def run(engine, node, actor, action, args, now=None):
    if action == 'person':
        with engine.connect() as conn:
            if type(args.get('email')) is str and 3 <= len(args['email']) <= 254:
                address = conn.execute(select(email.c.address).where(func.lower(email.c.email) == args['email'].strip().lower())).scalar()
            elif type(args.get('address')) is str and ADDRESS.fullmatch(args['address']):
                address = args['address']
            else:
                raise ValueError('INVALID_REQUEST')
            row = address and conn.execute(select(people.c.address, people.c.number, people.c.nickname, people.c.revision)
                                           .where(people.c.address == address)).mappings().first()
            if not row:
                raise ValueError('ACCOUNT_NOT_FOUND')
            mail = conn.execute(select(email.c.email).where(email.c.address == address)).scalar()
            return {**dict(row), 'email': mail}
    if action == 'pool':
        with engine.begin() as conn:
            released = release_expired(conn, now or 0)
            total = conn.execute(select(func.count()).select_from(pool)).scalar_one()
            owned = conn.execute(select(func.count()).select_from(pool).where(pool.c.owner.is_not(None))).scalar_one()
            waiting = (conn.execute(select(func.count()).select_from(frozen).where(frozen.c.until > (now or 0))).scalar_one()
                       if inspect(conn).has_table(frozen.name) else 0)
            free = conn.execute(select(pool.c.number).where(pool.c.owner.is_(None)).order_by(pool.c.batch, pool.c.position)
                                .limit(20)).scalars().all()
            return {'node': node, 'total': total, 'owned': owned - waiting, 'frozen': waiting, 'next_free': free,
                    'released': released}
    if action == 'changes':
        after = args.get('after', 0)
        if type(after) is not int or after < 0:
            raise ValueError('INVALID_REQUEST')
        with engine.connect() as conn:
            if not inspect(conn).has_table(changes.name):
                return {'records': []}
            rows = conn.execute(select(changes).where(changes.c.id > after).order_by(changes.c.id).limit(100)).mappings().all()
            return {'records': [dict(r) for r in rows]}
    if action == 'install':
        envelope = args.get('pool')
        if type(envelope) is not dict:
            raise ValueError('INVALID_POOL')
        with engine.connect() as conn:
            authority = conn.execute(select(settings.c.key).where(settings.c.node == node)).scalar()
        if not authority:
            raise ValueError('AUTHORITY_UNKNOWN')
        install_pool(engine, envelope, node, bytes.fromhex(authority))
        return {'batch': envelope['payload']['batch'], 'numbers': envelope['payload']['numbers']}
    if action == 'rebind':
        address, number = args.get('address'), args.get('number')
        if type(address) is not str or not ADDRESS.fullmatch(address) or type(number) is not str or not NUMBER.fullmatch(number):
            raise ValueError('INVALID_REQUEST')
        old = rebind(engine, address, number, _note(actor, args), now=now)
        return {'address': address, 'old': old, 'new': number}
    raise ValueError('UNKNOWN_ACTION')


PERSON_PATH = '/people/number'
OWN_HISTORY = 20
OPERATOR = re.compile(r' \([A-Za-z0-9._@-]{1,64}\)$')


def own_number(engine, address):
    """The person's own number and the latest changes to it. Operator names stay out."""
    with engine.connect() as conn:
        number = conn.execute(select(people.c.number).where(people.c.address == address)).scalar()
        if number is None:
            raise ValueError('ACCOUNT_NOT_FOUND')
        rows = (conn.execute(select(changes.c.at, changes.c.old, changes.c.new, changes.c.reason).where(changes.c.address == address)
                             .order_by(changes.c.id.desc()).limit(OWN_HISTORY)).mappings().all()
                if inspect(conn).has_table(changes.name) else [])
    return {'number': number, 'changes': [{'at': r['at'], 'old': r['old'], 'new': r['new'],
                                           'reason': OPERATOR.sub('', r['reason'])} for r in rows]}


def mount_person_reads(app, engine, verifier, clock):
    """GET /people/number with the person's own Matrix bearer: only their own number and history.
    Main AI calls this for the person it serves; the node's privacy layer lets only the bearer through."""
    from flask import jsonify, request
    seen = {}

    @app.get(PERSON_PATH)
    def person_number():
        header = request.headers.get('Authorization', '')
        if request.args or request.headers.get('Cookie') or not header.startswith('Bearer '):
            return jsonify(error='LOGIN_REQUIRED'), 401
        try:
            address = verifier.account(header[7:])
        except Exception as error:
            status = getattr(error, 'status', 503)
            return jsonify(error='LOGIN_REQUIRED' if status in (401, 403) else 'UNAVAILABLE'), status if status in (401, 403) else 503
        now = int(clock())
        recent = [t for t in seen.get(address, []) if t > now - 60]
        if len(recent) >= 30:
            return jsonify(error='RATE_LIMITED'), 429
        seen[address] = recent + [now]
        try:
            result = own_number(engine, address)
        except ValueError:
            return jsonify(error='ACCOUNT_NOT_FOUND'), 404
        except Exception:
            return jsonify(error='UNAVAILABLE'), 503
        response = jsonify(result)
        response.headers['Cache-Control'] = 'no-store'
        return response


def create_node_admin_app(engine, node, key, audience, nonce_database, clock=None, verifier=None):
    import time
    clock = clock or time.time
    app = signed_app(PATH, DOMAIN, READS | CHANGES, key, audience, nonce_database,
                     lambda actor, action, args, now: run(engine, node, actor, action, args, now), clock)
    if verifier is not None:
        mount_person_reads(app, engine, verifier, clock)
    return app


def matrix_verifier(engine, node, matrix_url):
    from guduu_node_org.workspace import MatrixWorkspaceVerifier
    from .schema import account

    def subject_kind(address):
        with engine.connect() as conn:
            return conn.execute(select(account.c.kind).where(account.c.address == address, account.c.status == 'active')).scalar()
    return MatrixWorkspaceVerifier(base_url=matrix_url, server_name=node, subject_kind=subject_kind)


def app_from_env():
    """GUDUU_IDENTITY_CONFIG (the identity service's own config), GUDUU_NODE_NUMBER_ADMIN_KEY (a 32-byte
    key file), GUDUU_NODE_NUMBER_ADMIN_AUDIENCE (the exact address the console calls) and
    GUDUU_NODE_NUMBER_ADMIN_NONCES (a private SQLite file). People read their own number when the
    identity config names organization_matrix_url."""
    from pathlib import Path
    from .serve import engine_from_config, load_config
    config = load_config(os.environ['GUDUU_IDENTITY_CONFIG'])
    engine = engine_from_config(config)
    verifier = matrix_verifier(engine, config['server_name'], config['organization_matrix_url']) if config.get('organization_matrix_url') else None
    return create_node_admin_app(engine, config['server_name'],
                                 Path(os.environ['GUDUU_NODE_NUMBER_ADMIN_KEY']).read_bytes(),
                                 os.environ['GUDUU_NODE_NUMBER_ADMIN_AUDIENCE'], os.environ['GUDUU_NODE_NUMBER_ADMIN_NONCES'],
                                 verifier=verifier)
