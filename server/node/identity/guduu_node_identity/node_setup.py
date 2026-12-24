# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Fresh deployment settings and explicit local-operator activation.

This never converts an existing node or grants product-finance permissions.
"""
import json
import os
from pathlib import Path
import re
import secrets
from urllib.parse import urlsplit
from flask import abort, redirect, request, session
from sqlalchemy import BigInteger, Column, MetaData, String, Table, Text, insert, select, update

metadata=MetaData()
state=Table('identity_node_setup',metadata,
    Column('slot',String(16),primary_key=True),Column('binding',Text,nullable=False),
    Column('revision',BigInteger,nullable=False),Column('name',String(80),nullable=False),
    Column('logo_url',String(512),nullable=False),Column('status',String(24),nullable=False),
    Column('receipt',Text,nullable=True),Column('confirmed_by',String(44),nullable=True),
    Column('confirmed_at',BigInteger,nullable=True))


def validate(config):
    required={'node_id','organization_id','deployment_kind','release_sha256','product_name','logo_url','federation_enabled'}
    if not isinstance(config,dict) or set(config)!=required:raise ValueError('Invalid deployment configuration')
    if config['deployment_kind'] not in ('ecosystem','oem'):raise ValueError('Fresh installation cannot adopt an official node')
    if not re.fullmatch(r'[a-z0-9][a-z0-9_-]{0,63}',config['node_id']):raise ValueError('Invalid node')
    if not re.fullmatch(r'[0-9a-f-]{36}',config['organization_id']):raise ValueError('Invalid organization')
    if not re.fullmatch(r'[0-9a-f]{64}',config['release_sha256']):raise ValueError('Pinned release required')
    if config['federation_enabled'] is not True:raise ValueError('New deployments require federation enabled')
    clean_settings(config['deployment_kind'],config['product_name'],config['logo_url'],allow_empty=True)
    return dict(config)


def clean_settings(kind,name,logo,allow_empty=False):
    if not isinstance(name,str) or not 1<=len(name.strip())<=80 or any(ord(c)<32 for c in name):raise ValueError('Invalid name')
    name=name.strip()
    if kind=='ecosystem' and (not name.startswith('GuDuu-') or not 1<=len(name[6:].strip())<=64):raise ValueError('GuDuu prefix is required')
    if allow_empty and logo=='':return name,logo
    if not isinstance(logo,str) or not 1<=len(logo)<=512 or re.search(r'[\s\\]',logo):raise ValueError('Invalid logo')
    try:u=urlsplit(logo)
    except ValueError:raise ValueError('Invalid logo') from None
    if u.scheme!='https' or not u.hostname or not re.fullmatch(r'[A-Za-z0-9.-]+',u.hostname) or u.username or u.password or u.port not in (None,443):raise ValueError('HTTPS logo required')
    return name,logo


def install(engine,config):
    config=validate(config)
    from .schema import account
    # Explicit installer only. An existing user population must never be adopted.
    with engine.connect() as conn:
        if conn.execute(select(account.c.address).limit(1)).first():raise ValueError('Existing node requires a separate upgrade, not fresh installation')
    metadata.create_all(engine)
    binding=json.dumps(config,sort_keys=True)
    with engine.begin() as conn:
        row=conn.execute(select(state)).mappings().first()
        if row:
            if row['binding']!=binding:raise ValueError('Deployment binding cannot change')
        else:conn.execute(insert(state).values(slot='first',binding=binding,revision=0,name=config['product_name'],logo_url=config['logo_url'],status='installed'))


class NodeSetup:
    def __init__(self,engine,config,receipt_path=None):
        self.engine,self.config=engine,validate(config)
        self.receipt_path=Path(receipt_path) if receipt_path else None
        if self.receipt_path and (not self.receipt_path.is_absolute() or self.receipt_path.name != "receipt.json"):raise ValueError("Invalid receipt export path")
        row=self.read()
        if row['binding']!=json.dumps(self.config,sort_keys=True):raise ValueError('Explicit matching setup initialization required')

    def read(self):
        with self.engine.connect() as conn:return dict(conn.execute(select(state).where(state.c.slot=='first')).mappings().one())

    def save(self,revision,name,logo):
        name,logo=clean_settings(self.config['deployment_kind'],name,logo)
        with self.engine.begin() as conn:
            result=conn.execute(update(state).where(state.c.slot=='first',state.c.revision==revision,state.c.status.in_(('installed','configured'))).values(name=name,logo_url=logo,revision=revision+1,status='configured'))
            if result.rowcount!=1:raise ValueError('Setup changed; reload')

    def confirm(self,revision,actor,issuer,now):
        with self.engine.begin() as conn:
            row=conn.execute(select(state).with_for_update()).mappings().one()
            if row['status']=='active':return json.loads(row['receipt'])
            if row['revision']!=revision or row['status']!='configured':raise ValueError('Save settings before activation')
            receipt=dict(schema=1,request_id=secrets.token_hex(16),node_id=self.config['node_id'],organization_id=self.config['organization_id'],
                deployment_kind=self.config['deployment_kind'],release_sha256=self.config['release_sha256'],
                product_name=row['name'],logo_url=row['logo_url'],federation_enabled=True,
                issuer=issuer,operator_subject=actor,confirmed_at=now,revision=revision+1)
            changed=conn.execute(update(state).where(state.c.slot=='first',state.c.revision==revision,state.c.status=='configured').values(status='active',revision=revision+1,receipt=json.dumps(receipt,sort_keys=True),confirmed_by=actor,confirmed_at=now))
            if changed.rowcount!=1:raise ValueError('Setup changed; reload')
            return receipt

    def export_receipt(self):
        if not self.receipt_path:return
        row=self.read()
        if not row['receipt']:return
        target=self.receipt_path
        if target.is_symlink() or target.parent.is_symlink():raise ValueError('Unsafe receipt path')
        temporary=target.with_name('receipt-'+secrets.token_hex(8)+'.tmp')
        fd=os.open(temporary,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
        with os.fdopen(fd,'w') as f:f.write(row['receipt']);f.flush();os.fsync(f.fileno())
        os.replace(temporary,target)

    def mount(self,app,trust,current_address,check_csrf,page,now,federation_store,issuer):
        @app.after_request
        def brand_policy(response):
            logo=self.read()['logo_url']
            if logo:
                origin='https://'+urlsplit(logo).netloc
                csp=response.headers.get('Content-Security-Policy','')
                response.headers['Content-Security-Policy']=csp.replace("img-src 'self';","img-src 'self' "+origin+';')
            return response

        @app.context_processor
        def deployment_brand():
            row=self.read()
            return dict(node_brand_name=row['name'],node_brand_logo=row['logo_url'])

        def operator():
            actor=current_address()
            if not trust or not trust.can_operate(actor,federation_store):abort(403)
            if type(session.get('auth_time')) is not int or not 0<=now()-session['auth_time']<=300:abort(403)
            return actor

        @app.get('/node-admin/organization-setup')
        def organization_setup():
            if current_address() is None:return redirect('/node-admin/setup',code=303)
            operator()
            self.export_receipt()
            return page('node_setup.html',setup=self.read(),deployment=self.config)

        @app.post('/node-admin/organization-setup')
        def organization_setup_save():
            check_csrf();actor=operator()
            try:
                revision=int(request.form.get('revision','-1'))
                if request.form.get('action')=='save':self.save(revision,('GuDuu-'+request.form.get('name_suffix','')) if self.config['deployment_kind']=='ecosystem' else request.form.get('name',''),request.form.get('logo_url',''))
                elif request.form.get('action')=='confirm':self.confirm(revision,actor,issuer,now())
                else:abort(400)
            except ValueError:abort(409)
            self.export_receipt()
            return redirect('/node-admin/organization-setup',code=303)

        @app.get('/node-admin/activation-receipt')
        def activation_receipt():
            operator();row=self.read()
            if row['status']!='active':abort(409)
            response=app.response_class(row['receipt'],mimetype='application/json')
            response.headers.update({'Cache-Control':'no-store','Content-Disposition':'attachment; filename="guduu-node-activation.json"'})
            return response

        @app.before_request
        def installation_gate():
            # Identity discovery/login stays available for the nominated administrator.
            if self.read()['status']!='active' and request.path.startswith('/organizations'):
                abort(503,description='Node administrator setup is pending')
