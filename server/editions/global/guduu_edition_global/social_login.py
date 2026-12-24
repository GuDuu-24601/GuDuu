# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Global-edition Google/Apple code exchange; tokens are never retained."""
import base64, hashlib, http.client, json, re, ssl
from urllib.parse import urlencode, urlsplit
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec
from joserfc import jwt
from joserfc.jwk import ECKey, RSAKey

class SocialProviders:
    names = {'google':'Google','apple':'Apple'}
    endpoints = {
        'google': ('https://accounts.google.com','https://accounts.google.com/o/oauth2/v2/auth','https://oauth2.googleapis.com/token','https://www.googleapis.com/oauth2/v3/certs'),
        'apple': ('https://appleid.apple.com','https://appleid.apple.com/auth/authorize','https://appleid.apple.com/auth/token','https://appleid.apple.com/auth/keys')}

    def validate(self, provider, config):
        if provider not in self.names or set(config) != {'client_id','secret','team_id','key_id'}: raise ValueError('Invalid configuration')
        if not re.fullmatch(r'[A-Za-z0-9._-]{3,255}', config['client_id']): raise ValueError('Invalid client ID')
        if provider == 'google':
            if not config['client_id'].endswith('.apps.googleusercontent.com') or not 16 <= len(config['secret']) <= 4096 or config['team_id'] or config['key_id']: raise ValueError('Invalid configuration')
        else:
            if not all(re.fullmatch(r'[A-Z0-9]{10}',config[k]) for k in ('team_id','key_id')): raise ValueError('Invalid identifiers')
            key = serialization.load_pem_private_key(config['secret'].encode(),password=None)
            if not isinstance(key,ec.EllipticCurvePrivateKey) or not isinstance(key.curve,ec.SECP256R1): raise ValueError('P-256 required')

    def authorization(self, provider, config, callback, state, nonce, verifier):
        args = dict(client_id=config['client_id'],redirect_uri=callback,response_type='code',state=state,nonce=nonce)
        if provider == 'google':
            args.update(scope='openid email',prompt='select_account',code_challenge_method='S256',code_challenge=base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b'=').decode())
        else: args.update(scope='email',response_mode='form_post')
        return self.endpoints[provider][1]+'?'+urlencode(args)

    def _json(self, url, body=None):
        parsed=urlsplit(url)  # Fixed constants only; no redirects or environment proxies.
        conn=http.client.HTTPSConnection(parsed.hostname,timeout=8,context=ssl.create_default_context())
        try:
            conn.request('POST' if body is not None else 'GET',parsed.path,urlencode(body) if body is not None else None,{'Accept':'application/json','Content-Type':'application/x-www-form-urlencoded'})
            response=conn.getresponse()
            if response.status!=200 or response.getheader('Content-Type','').split(';')[0]!='application/json': raise ValueError('Provider unavailable')
            raw=response.read(65537)
            if len(raw)>65536: raise ValueError('Response too large')
            value=json.loads(raw)
            if not isinstance(value,dict): raise ValueError('Invalid response')
            return value
        finally: conn.close()

    def exchange(self, provider, config, code, callback, nonce, verifier, now):
        secret=config['secret']
        if provider=='apple':
            secret=jwt.encode({'alg':'ES256','kid':config['key_id']},{'iss':config['team_id'],'sub':config['client_id'],'aud':'https://appleid.apple.com','iat':now,'exp':now+300},ECKey.import_key(secret.encode()))
        body=dict(client_id=config['client_id'],client_secret=secret,code=code,redirect_uri=callback,grant_type='authorization_code')
        if provider=='google': body['code_verifier']=verifier
        encoded=self._json(self.endpoints[provider][2],body).get('id_token')
        if not isinstance(encoded,str) or not 1<=len(encoded)<=16384: raise ValueError('Missing ID token')
        return self.verify(provider,config,encoded,self._json(self.endpoints[provider][3]),nonce,now)

    def verify(self, provider, config, encoded, jwks, nonce, now):
        header=json.loads(base64.urlsafe_b64decode(encoded.split('.')[0]+'==='))
        if not isinstance(header.get('kid'),str) or not header['kid'] or header.get('alg')!='RS256' or any(k in header for k in ('jku','jwk','x5u','crit')): raise ValueError('Unsupported signature')
        keys=jwks.get('keys',[])
        if not isinstance(keys,list) or not 1<=len(keys)<=20: raise ValueError('Invalid key set')
        matches=[k for k in keys if k.get('kid')==header.get('kid') and k.get('kty')=='RSA' and k.get('use','sig')=='sig' and k.get('alg','RS256')=='RS256']
        if len(matches)!=1: raise ValueError('Signing key not found')
        key=RSAKey.import_key(matches[0])
        if key.public_key.key_size<2048: raise ValueError('Weak key')
        c=jwt.decode(encoded,key,algorithms=['RS256']).claims
        issuers=(self.endpoints[provider][0],'accounts.google.com') if provider=='google' else (self.endpoints[provider][0],)
        if c.get('iss') not in issuers or c.get('aud') not in (config['client_id'],[config['client_id']]) or c.get('azp',config['client_id'])!=config['client_id'] or c.get('nonce')!=nonce: raise ValueError('Identity mismatch')
        if any(type(c.get(k)) is not int for k in ('iat','exp')) or not now-600<=c['iat']<=now+30 or not now<c['exp']<=c['iat']+86400: raise ValueError('Invalid time')
        if 'nbf' in c and (type(c['nbf']) is not int or c['nbf']>now+30): raise ValueError('Not yet valid')
        if not isinstance(c.get('sub'),str) or not 1<=len(c['sub'])<=255: raise ValueError('Invalid subject')
        return {'issuer':self.endpoints[provider][0],'subject':c['sub'],'email':c.get('email','') if c.get('email_verified') in (True,'true') else ''}
