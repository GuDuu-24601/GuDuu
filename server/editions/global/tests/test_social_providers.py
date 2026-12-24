# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec
from joserfc import jwt
from joserfc.jwk import RSAKey, ECKey
from guduu_edition_global.social_login import SocialProviders

@pytest.fixture
def signed():
    key=RSAKey.generate_key(2048,parameters={'kid':'test-key'})
    claims=dict(iss='https://accounts.google.com',sub='person-1',aud='web.apps.googleusercontent.com',nonce='browser-nonce',iat=1800000000,exp=1800003600,email='person@example.com',email_verified=True)
    return key,claims

def test_verified_signature_and_claims(signed):
    key,c=signed;adapter=SocialProviders();config={'client_id':c['aud']}
    encoded=jwt.encode({'alg':'RS256','kid':'test-key'},c,key)
    assert adapter.verify('google',config,encoded,{'keys':[key.as_dict(private=False)]},'browser-nonce',1800000000)['email']=='person@example.com'
    other=RSAKey.generate_key(2048,parameters={'kid':'test-key'})
    with pytest.raises(Exception): adapter.verify('google',config,encoded,{'keys':[other.as_dict(private=False)]},'browser-nonce',1800000000)

@pytest.mark.parametrize('field,value',[('iss','https://attacker.example'),('aud','other-client'),('azp','other-client'),('nonce','other-browser'),('exp',1799999999),('iat',1799999000),('iat',True),('nbf',1800001000),('sub','')])
def test_invalid_claims_rejected(signed,field,value):
    key,c=signed;config={'client_id':c['aud']};c[field]=value
    with pytest.raises(ValueError): SocialProviders().verify('google',config,jwt.encode({'alg':'RS256','kid':'test-key'},c,key),{'keys':[key.as_dict(private=False)]},'browser-nonce',1800000000)

def test_unverified_email_is_not_used(signed):
    key,c=signed;c['email_verified']=False
    result=SocialProviders().verify('google',{'client_id':c['aud']},jwt.encode({'alg':'RS256','kid':'test-key'},c,key),{'keys':[key.as_dict(private=False)]},'browser-nonce',1800000000)
    assert result['email']==''

def test_apple_code_exchange_uses_signed_short_lived_secret(signed,monkeypatch):
    rsa,c=signed;c.update(iss='https://appleid.apple.com',aud='co.guduu.web')
    private=ec.generate_private_key(ec.SECP256R1());pem=private.private_bytes(serialization.Encoding.PEM,serialization.PrivateFormat.PKCS8,serialization.NoEncryption()).decode()
    config=dict(client_id=c['aud'],secret=pem,team_id='ABCDEFGHIJ',key_id='KLMNOPQRST')
    adapter=SocialProviders();adapter.validate('apple',config);calls=[]
    def fetch(url,body=None):
        calls.append((url,body))
        return {'id_token':jwt.encode({'alg':'RS256','kid':'test-key'},c,rsa)} if body else {'keys':[rsa.as_dict(private=False)]}
    monkeypatch.setattr(adapter,'_json',fetch)
    assert adapter.exchange('apple',config,'code','https://id.example/social/callback/apple','browser-nonce','unused',1800000000)['subject']=='person-1'
    body=calls[0][1];secret=jwt.decode(body['client_secret'],ECKey.import_key(pem),algorithms=['ES256']).claims
    assert secret==dict(iss=config['team_id'],sub=c['aud'],aud='https://appleid.apple.com',iat=1800000000,exp=1800000300)
    assert 'code_verifier' not in body
    assert 'response_mode=form_post' in adapter.authorization('apple',config,'https://id.example/callback','state','nonce','verifier')
