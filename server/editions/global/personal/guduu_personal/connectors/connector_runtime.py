# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Signed product-operator configuration bridge, separate from user OAuth grants."""
import hashlib,hmac,json,os,re,sqlite3,time,tempfile
from pathlib import Path
from flask import request,jsonify
PATH='/personal-ai/internal/connectors/v1'
DOMAIN='guduu-connectors-v1'
ROOT=None
PROVIDERS=('google','x','github','notion','dropbox','slack')

def path(provider,legacy):
    target=ROOT/(provider+'.json') if ROOT else None
    return target if target and target.exists() else Path(legacy)

def read_config(provider):
    legacy=os.environ.get('PERSONAL_'+provider.upper()+'_CONFIG','/platform/'+provider+'-connector.json')
    p=path(provider,legacy)
    try:
        if p.is_symlink() or p.stat().st_mode&0o077:return {}
        value=json.loads(p.read_text())
        if not isinstance(value,dict):return {}
        return value
    except (OSError,ValueError):return {}

def summary(provider):
    cfg=read_config(provider)
    enabled=cfg.get('enabled',True)
    ready=bool(enabled and cfg.get('client_id') and (provider=='github' or cfg.get('client_secret')))
    return {'provider':provider,'revision':cfg.get('_admin_revision',0),'enabled':enabled,'client_id':cfg.get('client_id',''),
            'redirect_uri':cfg.get('redirect_uri',''),'scopes':cfg.get('scopes',[]),'secret_configured':bool(cfg.get('client_secret')),
            'configured':ready,'implemented':True}

def apply(provider,data):
    if provider not in PROVIDERS:raise ValueError('UNSUPPORTED')
    if set(data)!={'revision','config','secret_action','secret'} or type(data['revision'])!=int or data['revision']<1:raise ValueError('INPUT')
    cfg=data['config']
    if type(cfg)!=dict or set(cfg)!={'enabled','client_id','redirect_uri','scopes'} or type(cfg['enabled'])!=bool:raise ValueError('INPUT')
    if not isinstance(cfg['client_id'],str) or len(cfg['client_id'])>256:raise ValueError('INPUT')
    expected='' if provider=='github' else 'https://app.guduu.co/personal-ai/'+provider+'/callback'
    if cfg['redirect_uri']!=expected:raise ValueError('CALLBACK')
    if not isinstance(cfg['scopes'],list) or len(cfg['scopes'])>30:raise ValueError('INPUT')
    action=data['secret_action'];secret=data['secret']
    if action not in ('keep','replace','clear') or not isinstance(secret,str) or (action=='replace' and not 10<=len(secret)<=8192) or (action!='replace' and secret):raise ValueError('SECRET')
    old=read_config(provider);digest=hashlib.sha256(json.dumps(data,sort_keys=True,separators=(',',':')).encode()).hexdigest()
    revision=old.get('_admin_revision',0)
    if data['revision']==revision and old.get('_admin_digest')==digest:return summary(provider)
    if data['revision']<=revision:raise ValueError('REVISION')
    value={**old,**cfg,'_admin_revision':data['revision'],'_admin_digest':digest}
    if action=='replace':value['client_secret']=secret
    elif action=='clear':value.pop('client_secret',None)
    if provider=='x':value.setdefault('owners',[])
    fd,name=tempfile.mkstemp(prefix=provider+'.',dir=ROOT)
    try:
        with os.fdopen(fd,'w') as f:json.dump(value,f);f.flush();os.fsync(f.fileno())
        os.replace(name,ROOT/(provider+'.json'))
    finally:
        if os.path.exists(name):os.unlink(name)
    return summary(provider)

def mount(app,root,config_path):
    global ROOT
    ROOT=Path(root)/'connector-config';ROOT.mkdir(mode=0o700,exist_ok=True)
    @app.post(PATH)
    def connector_admin():
        if not config_path or request.headers.get('Origin') is not None or request.headers.get('Cookie') or request.args or not request.is_json or request.content_length is None or request.content_length>20000:return jsonify(error='FORBIDDEN'),403
        try:
            p=Path(config_path)
            if p.is_symlink() or p.stat().st_mode&0o077:raise ValueError()
            cfg=json.loads(p.read_text());secret=bytes.fromhex(cfg['secret']);raw=request.get_data()
            stamp=request.headers.get('X-GuDuu-Connector-Time','');nonce=request.headers.get('X-GuDuu-Connector-Nonce','')
            if len(secret)!=32 or not re.fullmatch('[0-9]{10}',stamp) or abs(time.time()-int(stamp))>60 or not re.fullmatch('[a-f0-9]{32}',nonce):raise ValueError()
            msg='\n'.join([DOMAIN,cfg['audience'],'POST',PATH,stamp,nonce,hashlib.sha256(raw).hexdigest()])
            if not hmac.compare_digest(hmac.new(secret,msg.encode(),hashlib.sha256).hexdigest(),request.headers.get('X-GuDuu-Connector-Signature','')):raise ValueError()
            body=json.loads(raw)
            if body.get('node_id')!=cfg['node_id'] or cfg.get('read_enabled') is not True:raise ValueError()
            with sqlite3.connect(ROOT/'requests.sqlite3',timeout=10) as c:
                c.execute('CREATE TABLE IF NOT EXISTS nonces(id TEXT PRIMARY KEY,expires INTEGER NOT NULL)');c.execute('BEGIN IMMEDIATE')
                c.execute('DELETE FROM nonces WHERE expires<?',(time.time(),));c.execute('INSERT INTO nonces VALUES(?,?)',(nonce,time.time()+120))
                if body.get('action')=='read' and set(body)=={'node_id','action'}:result={'items':[summary(x) for x in PROVIDERS]}
                elif body.get('action')=='apply' and set(body)=={'node_id','action','provider','data'}:result=apply(body['provider'],body['data'])
                else:raise ValueError()
            return jsonify(node_id=cfg['node_id'],**result)
        except (ValueError,KeyError,TypeError,sqlite3.IntegrityError):return jsonify(error='CONNECTOR_REJECTED'),409
        except OSError:return jsonify(error='CONNECTOR_UNAVAILABLE'),503
