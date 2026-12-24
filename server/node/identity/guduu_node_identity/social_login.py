# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Optional browser-bound social sign-in and operator configuration. No email merging."""
import hashlib, json, secrets
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from sqlalchemy import BigInteger, Boolean, Column, Integer, LargeBinary, MetaData, String, Table, UniqueConstraint, insert, select, update, inspect
from sqlalchemy.exc import IntegrityError
from guduu_identity import CustodialKeyring, generate_account_key, normalize_email
from . import schema
from .settings import _derive
from .service import IdentityError

metadata=MetaData()
configs=Table('identity_social_config',metadata,
    Column('provider',String(32),primary_key=True),Column('version',Integer,nullable=False),
    Column('enabled',Boolean,nullable=False),Column('tested',Boolean,nullable=False),Column('payload',LargeBinary,nullable=False))
transactions=Table('identity_social_transaction',metadata,
    Column('digest',String(64),primary_key=True),Column('provider',String(32),nullable=False),
    Column('version',Integer,nullable=False),Column('binding',String(64),nullable=False),
    Column('expires_at',BigInteger,nullable=False),Column('stage',String(16),nullable=False),Column('payload',LargeBinary,nullable=False))
links=Table('identity_social_link',metadata,
    Column('provider',String(32),primary_key=True),Column('client_id',String(255),primary_key=True),Column('subject',String(255),primary_key=True),
    Column('address',String(44),nullable=False),Column('created_at',BigInteger,nullable=False),
    UniqueConstraint('provider','client_id','address'))

def install_schema(engine): metadata.create_all(engine)
def digest(value): return hashlib.sha256(value.encode()).hexdigest()
def failure(key='social.failed',status=400): return IdentityError('IDENTITY_SOCIAL',key,status)

class SocialLogin:
    def __init__(self,engine,settings,adapter):
        for table in metadata.tables.values():
            if not inspect(engine).has_table(table.name) or not set(table.columns.keys()) <= {c['name'] for c in inspect(engine).get_columns(table.name)}:
                raise schema.SchemaError('Install optional social login tables explicitly')
        self.engine,self.settings,self.adapter=engine,settings,adapter
        self.cipher=AESGCM(_derive(settings.master_key,'social-login-v1'))
        self.keyring=CustodialKeyring(settings.master_key,settings.master_key_version)
    def seal(self,key,value):
        nonce=secrets.token_bytes(12)
        return nonce+self.cipher.encrypt(nonce,json.dumps(value).encode(),f'{self.settings.issuer}|social-v1|{self.settings.master_key_version}|{key}'.encode())
    def open(self,key,value):
        return json.loads(self.cipher.decrypt(value[:12],value[12:],f'{self.settings.issuer}|social-v1|{self.settings.master_key_version}|{key}'.encode()))
    def config(self,provider,conn=None,*,lock=False):
        if provider not in self.adapter.names: raise failure()
        if conn is None:
            with self.engine.connect() as c: return self.config(provider,c)
        row=conn.execute(select(configs).where(configs.c.provider==provider).with_for_update() if lock else select(configs).where(configs.c.provider==provider)).mappings().first()
        if not row: return None
        return {**row,'data':self.open('config:'+provider,row['payload'])}
    def available(self):
        return [p for p in self.adapter.names if (c:=self.config(p)) and c['enabled'] and c['tested']]
    def save(self,provider,version,data,actor,now,store):
        self.adapter.validate(provider,data)
        try:
            with self.engine.begin() as conn:
                values=dict(version=version+1,enabled=False,tested=False,payload=self.seal('config:'+provider,data))
                if version==0: conn.execute(insert(configs).values(provider=provider,**values))
                elif conn.execute(update(configs).where(configs.c.provider==provider,configs.c.version==version).values(**values)).rowcount!=1: raise failure('social.changed',409)
        except IntegrityError: raise failure('social.changed',409) from None
        store.record_event('social_config',subject=actor,ok=True,detail=provider,now=now)
    def enable(self,provider,version,enabled):
        with self.engine.begin() as conn:
            where=(configs.c.provider==provider,configs.c.version==version)
            if enabled: where+= (configs.c.tested.is_(True),)
            # Invalidates pending login/test transactions on any policy change.
            if conn.execute(update(configs).where(*where).values(enabled=enabled,version=version+1)).rowcount!=1: raise failure('social.changed',409)
    def begin(self,provider,binding,context,now):
        config=self.config(provider)
        if not config or (context['mode']!='test' and not(config['enabled'] and config['tested'])): raise failure('social.unavailable',403)
        state,nonce,verifier=(secrets.token_urlsafe(32) for _ in range(3))
        payload={**context,'nonce':nonce,'verifier':verifier}
        with self.engine.begin() as conn:
            conn.execute(insert(transactions).values(digest=digest(state),provider=provider,version=config['version'],binding=digest(binding),expires_at=now+600,stage='pending',payload=self.seal('tx:'+digest(state),payload)))
        return state,self.adapter.authorization(provider,config['data'],self.settings.issuer+'/social/callback/'+provider,state,nonce,verifier)
    def browser_return_origin(self, provider, state, now):
        # Transport only: never consume state or exchange a provider code here.
        # Only a configured local web origin recorded at initiation may receive it.
        target = (self.settings.web_client_url or '').rstrip('/')
        if not target or target == self.settings.issuer:
            return None
        if not isinstance(state, str) or not 1 <= len(state) <= 128:
            return None
        with self.engine.connect() as conn:
            row = conn.execute(select(transactions).where(
                transactions.c.digest == digest(state), transactions.c.provider == provider,
                transactions.c.stage == 'pending', transactions.c.expires_at > now)).mappings().first()
            if not row:
                return None
            payload = self.open('tx:' + row['digest'], row['payload'])
            if payload.get('native_desktop') or payload.get('browser_return_origin') != target:
                return None
            config = self.config(provider, conn)
            if not config or config['version'] != row['version'] or not config['enabled']:
                raise failure('social.changed', 409)
            return target

    def native_return_enabled(self,provider,state,now):
        # This read-only check authorizes transport, never account access. The
        # returning app must still claim with the original cookie and CSRF.
        if not isinstance(state,str) or not 1<=len(state)<=128: return False
        with self.engine.connect() as conn:
            row=conn.execute(select(transactions).where(transactions.c.digest==digest(state),
                transactions.c.provider==provider,transactions.c.stage=='pending',transactions.c.expires_at>now)).mappings().first()
            if not row: return False
            payload=self.open('tx:'+row['digest'],row['payload'])
            if payload.get('native_desktop') is not True or payload.get('mode')!='login': return False
            config=self.config(provider,conn)
            if not config or config['version']!=row['version'] or not config['enabled']: raise failure('social.changed',409)
            return True
    def claim(self,state,binding,stage,next_stage,now,provider=None):
        if not isinstance(state,str) or len(state)>128 or not binding: raise failure()
        with self.engine.begin() as conn:
            where=[transactions.c.digest==digest(state),transactions.c.binding==digest(binding),transactions.c.stage==stage,transactions.c.expires_at>now]
            if provider: where.append(transactions.c.provider==provider)
            if conn.execute(update(transactions).where(*where).values(stage=next_stage)).rowcount!=1: raise failure()
            row=conn.execute(select(transactions).where(transactions.c.digest==digest(state))).mappings().one()
            config=self.config(row['provider'],conn)
            if not config or config['version']!=row['version']: raise failure('social.changed',409)
            return row,config,self.open('tx:'+row['digest'],row['payload'])
    def callback(self,provider,state,binding,code,now):
        row,config,payload=self.claim(state,binding,'pending','exchanging',now,provider)
        if not isinstance(code,str) or not 1<=len(code)<=4096: raise failure()
        try:
            identity=self.adapter.exchange(provider,config['data'],code,self.settings.issuer+'/social/callback/'+provider,payload['nonce'],payload['verifier'],now)
        except Exception: raise failure() from None
        payload.pop('verifier',None);payload.pop('nonce',None);payload['identity']=identity
        with self.engine.begin() as conn:
            conn.execute(update(transactions).where(transactions.c.digest==row['digest'],transactions.c.stage=='exchanging').values(stage='verified',payload=self.seal('tx:'+row['digest'],payload)))
    def provision(self,provider,config,identity,now,*,owner=None,allow_registration=False):
        # Canonical provider is injected by the edition; issuer is not browser input.
        subject=identity['subject']; client_id=config['data']['client_id']
        try:
            with self.engine.begin() as conn:
                live=self.config(provider,conn,lock=True)
                if not live or live['version']!=config['version'] or not live['enabled']: raise failure('social.changed',409)
                link=conn.execute(select(links).where(links.c.provider==provider,links.c.client_id==client_id,links.c.subject==subject)).mappings().first()
                if link:
                    if owner and link['address']!=owner: raise failure('social.linked',409)
                    return link['address']
                if owner:
                    account=conn.execute(select(schema.account).where(schema.account.c.address==owner,schema.account.c.status=='active',schema.account.c.custody=='node',schema.account.c.kind=='person')).mappings().first()
                    if not account: raise failure()
                    address=owner
                else:
                    if not allow_registration: raise failure('server.invite_required',403)
                    try: email=normalize_email(identity.get('email',''))
                    except Exception: raise failure('social.email_required',403) from None
                    # Existing mailbox requires an explicit, freshly authenticated link.
                    if conn.execute(select(schema.email.c.address).where(schema.email.c.email==email)).first(): raise failure('social.bind_existing',409)
                    key=generate_account_key();sealed=self.keyring.seal(key);address=key.address;name=''  # Use the allocated GuDuu number, not the email prefix.
                    conn.execute(insert(schema.account).values(address=address,kind='person',custody='node',issuer=self.settings.server_name,display_name=name,status='active',created_at=now))
                    conn.execute(insert(schema.email).values(email=email,address=address,verified_at=now))
                    conn.execute(insert(schema.custodial_key).values(address=address,master_key_version=sealed.master_key_version,nonce=sealed.nonce,ciphertext=sealed.ciphertext))
                    from .people import ensure_person
                    ensure_person(conn,address,name)
                conn.execute(insert(links).values(provider=provider,client_id=client_id,subject=subject,address=address,created_at=now))
                return address
        except IntegrityError: raise failure('social.linked',409) from None
