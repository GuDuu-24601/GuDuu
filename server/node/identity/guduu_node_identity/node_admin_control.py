# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Explicitly enabled, reviewed operator replacement with a durable node receipt."""
import hashlib
import hmac
import json
import re
import time
from pathlib import Path
from uuid import UUID
from flask import request, jsonify
from sqlalchemy import MetaData, Table, Column, String, Integer, BigInteger, Text, select, insert, update, delete, inspect, func
from sqlalchemy.exc import IntegrityError
from .schema import account, email
from .federation_store import links
from .admin_bootstrap import validated_email

PATH = '/internal/node-administrator/v1'
DOMAIN = 'guduu-node-admin-v1'
metadata = MetaData()
state = Table('identity_reviewed_operator', metadata,
    Column('slot', Integer, primary_key=True), Column('revision', Integer, nullable=False),
    Column('address', String(44), nullable=True), Column('request_id', String(36), nullable=True))
receipts = Table('identity_operator_receipt', metadata,
    Column('id', String(36), primary_key=True), Column('fingerprint', String(64), nullable=False),
    Column('revision', Integer, nullable=False), Column('address', String(44), nullable=False),
    Column('before_json', Text, nullable=False), Column('reviewer', String(160), nullable=False),
    Column('reason', String(500), nullable=False), Column('created', BigInteger, nullable=False))
nonces = Table('identity_operator_nonce', metadata,
    Column('id', String(32), primary_key=True), Column('expires', BigInteger, nullable=False))


def install(engine):
    metadata.create_all(engine)
    with engine.begin() as c:
        if c.execute(select(state.c.slot)).first() is None:
            c.execute(insert(state).values(slot=1, revision=0))


class ReviewedOperators:
    def __init__(self, engine, server, configured):
        self.engine, self.server, self.configured = engine, server, configured
        if any(not inspect(engine).has_table(t.name) for t in metadata.tables.values()):
            raise ValueError('Explicit reviewed operator migration required')
        with engine.connect() as c:
            if c.execute(select(state.c.slot).where(state.c.slot == 1)).scalar() != 1:
                raise ValueError('Explicit reviewed operator initialization required')

    def operators(self):
        with self.engine.connect() as c:
            row = c.execute(select(state)).mappings().one()
        return frozenset([row['address']]) if row['revision'] else frozenset(self.configured())

    def apply(self, body):
        if type(body) is not dict or set(body) != {'request_id','email','revision','reviewer','reason'}:
            raise ValueError('INVALID_COMMAND')
        if str(UUID(body['request_id'])) != body['request_id'] or type(body['revision']) is not int or body['revision'] < 0:
            raise ValueError('INVALID_COMMAND')
        target = validated_email(body['email'])
        if any(not isinstance(body[k],str) or not 3 <= len(body[k].strip()) <= limit for k,limit in [('reviewer',160),('reason',500)]):
            raise ValueError('INVALID_COMMAND')
        fingerprint = hashlib.sha256(json.dumps(body,sort_keys=True,separators=(',',':')).encode()).hexdigest()
        with self.engine.begin() as c:
            current = c.execute(select(state).where(state.c.slot==1).with_for_update()).mappings().one()
            old = c.execute(select(receipts).where(receipts.c.id==body['request_id'])).mappings().first()
            if old:
                if old['fingerprint'] != fingerprint:raise ValueError('REQUEST_CONFLICT')
                return dict(request_id=old['id'],revision=old['revision'],address=old['address'],applied=True)
            if current['revision'] != body['revision']:raise ValueError('STALE_REVISION')
            matches = c.execute(select(account.c.address).join(email,email.c.address==account.c.address).where(
                func.lower(email.c.email)==target, email.c.verified_at>0, account.c.kind=='person',
                account.c.status=='active',account.c.issuer==self.server).with_for_update()).scalars().all()
            if len(matches)!=1:raise ValueError('VERIFIED_LOCAL_ACCOUNT_REQUIRED')
            address=matches[0]
            if c.execute(select(links.c.address).where(links.c.address==address)).first():raise ValueError('VERIFIED_LOCAL_ACCOUNT_REQUIRED')
            before=[current['address']] if current['revision'] else sorted(self.configured())
            # Compare-and-swap also covers SQLite, where FOR UPDATE is ignored.
            changed=c.execute(update(state).where(state.c.slot==1,state.c.revision==body['revision']).values(
                revision=body['revision']+1,address=address,request_id=body['request_id']))
            if changed.rowcount!=1:raise ValueError('STALE_REVISION')
            c.execute(insert(receipts).values(id=body['request_id'],fingerprint=fingerprint,revision=body['revision']+1,
                address=address,before_json=json.dumps(before),reviewer=body['reviewer'],reason=body['reason'],created=int(time.time())))
            return dict(request_id=body['request_id'],revision=body['revision']+1,address=address,applied=True)

    def mount(self, app, config_path):
        @app.post(PATH)
        def reviewed_node_administrator():
            if request.headers.get('Origin') is not None or request.headers.get('Cookie') or request.args or not request.is_json or request.content_length is None or request.content_length>8192:
                return jsonify(error='FORBIDDEN'),403
            try:
                p=Path(config_path)
                if not p.is_absolute() or p.is_symlink() or p.stat().st_mode&0o077:raise ValueError()
                cfg=json.loads(p.read_text());key=bytes.fromhex(cfg['secret']);raw=request.get_data()
                stamp=request.headers.get('X-GuDuu-Admin-Time','');nonce=request.headers.get('X-GuDuu-Admin-Nonce','')
                if cfg.get('changes_enabled') is not True or len(key)!=32 or not re.fullmatch('[0-9]{10}',stamp) or abs(time.time()-int(stamp))>60 or not re.fullmatch('[a-f0-9]{32}',nonce):raise ValueError()
                msg='\n'.join([DOMAIN,cfg['audience'],'POST',PATH,stamp,nonce,hashlib.sha256(raw).hexdigest()])
                if not hmac.compare_digest(hmac.new(key,msg.encode(),hashlib.sha256).hexdigest(),request.headers.get('X-GuDuu-Admin-Signature','')):raise ValueError()
                body=json.loads(raw)
                if type(body) is not dict or body.pop('node_id',None)!=cfg['node_id']:raise ValueError()
                with self.engine.begin() as c:
                    c.execute(delete(nonces).where(nonces.c.expires<int(time.time())))
                    c.execute(insert(nonces).values(id=nonce,expires=int(time.time())+120))
            except (ValueError,KeyError,TypeError,OSError,IntegrityError):return jsonify(error='FORBIDDEN'),403
            try:return jsonify(node_id=cfg['node_id'],**self.apply(body))
            except (ValueError,TypeError,KeyError,IntegrityError):return jsonify(error='ADMIN_CHANGE_REJECTED'),409
