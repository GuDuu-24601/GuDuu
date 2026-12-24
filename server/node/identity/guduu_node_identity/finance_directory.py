# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Opt-in machine-only local financial account directory; no credential material."""
import hashlib,hmac,json,re,time
from pathlib import Path
from flask import request,jsonify
from sqlalchemy import MetaData,Table,Column,String,BigInteger,select,insert,delete,or_,func,inspect
from sqlalchemy.exc import IntegrityError
from . import schema
from .people import people
metadata=MetaData()
nonces=Table('identity_finance_nonces',metadata,Column('id',String(32),primary_key=True),Column('expires',BigInteger,nullable=False))
PATH='/internal/account-finance-directory/v1'

def mount(app,engine,config_path):
    if not inspect(engine).has_table(nonces.name):raise ValueError('Install finance directory nonce schema explicitly')
    @app.post(PATH)
    def finance_directory():
        if request.headers.get('Origin') is not None or request.headers.get('Cookie') or request.args or not request.is_json or request.content_length is None or request.content_length>16384:return jsonify(error='FORBIDDEN'),403
        try:
            p=Path(config_path)
            if not p.is_absolute() or p.is_symlink() or p.stat().st_mode&0o077:raise ValueError()
            cfg=json.loads(p.read_text());key=bytes.fromhex(cfg['secret']);stamp=request.headers.get('X-GuDuu-Finance-Time','');nonce=request.headers.get('X-GuDuu-Finance-Nonce','');raw=request.get_data()
            if len(key)!=32 or not re.fullmatch('[0-9]{10}',stamp) or abs(time.time()-int(stamp))>60 or not re.fullmatch('[a-f0-9]{32}',nonce):raise ValueError()
            msg='\n'.join(['guduu-account-finance-v1',cfg['audience'],'POST',PATH,stamp,nonce,hashlib.sha256(raw).hexdigest()])
            if not hmac.compare_digest(hmac.new(key,msg.encode(),hashlib.sha256).hexdigest(),request.headers.get('X-GuDuu-Finance-Signature','')):raise ValueError()
            data=json.loads(raw)
            if set(data)!={'node_id','query','after','administrator','action'} or data['node_id']!=cfg['node_id'] or cfg.get('read_enabled') is not True or data['action']!='directory':raise ValueError()
            if not isinstance(data['query'],str) or len(data['query'])>254 or not isinstance(data['after'],str) or len(data['after'])>44 or not isinstance(data['administrator'],str) or not 1<=len(data['administrator'])<=160:raise ValueError()
            with engine.begin() as c:
                c.execute(delete(nonces).where(nonces.c.expires<time.time()));c.execute(insert(nonces).values(id=nonce,expires=int(time.time())+120))
        except (OSError,ValueError,KeyError,TypeError,IntegrityError):return jsonify(error='FORBIDDEN'),403
        a,e,p=schema.account,schema.email,people
        q=select(a.c.address,a.c.display_name,a.c.status,a.c.created_at,e.c.email,p.c.number).select_from(a.outerjoin(e,e.c.address==a.c.address).outerjoin(p,p.c.address==a.c.address)).where(a.c.kind=='person',a.c.address>data['after'])
        search=data['query'].strip()
        if search:q=q.where(or_(func.lower(e.c.email)==search.lower(),p.c.number==search,a.c.address==search,a.c.display_name.contains(search,autoescape=True)))
        with engine.connect() as c:rows=c.execute(q.order_by(a.c.address).limit(51)).mappings().all()
        return jsonify(node_id=cfg['node_id'],accounts=[dict(r) for r in rows[:50]],next_cursor=rows[49]['address'] if len(rows)>50 else None)
