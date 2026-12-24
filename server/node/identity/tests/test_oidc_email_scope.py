# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
import base64,json,hashlib
from dataclasses import replace
from urllib.parse import urlencode,urlsplit,parse_qs
import pytest
from joserfc import jwt
from joserfc.jwk import KeySet
from guduu_node_identity.oidc_email_scope import EmailScopeClient,apply_email_scope
from guduu_node_identity.federation_config import Federation
from guduu_node_identity.settings import ClientRegistration,SettingsError
from guduu_node_identity.oidc import RegisteredClient
from test_federation import Pair,SECRET


def test_opt_in_is_exact_and_other_peers_still_private(tmp_path):
    c=ClientRegistration('oem',b'k'*32,('https://oem.example/federation/callback/oem',))
    peer=ClientRegistration('peer',b'p'*32,('https://peer.example/federation/callback/peer',))
    f=Federation((),(c,peer));path=str(tmp_path/'federation.json');side=tmp_path/'federation.json.email-scopes'
    assert apply_email_scope(f,path)==f
    side.write_text(json.dumps([{'client_id':'oem','redirect_uri':c.redirect_uris[0]}]));side.chmod(0o600)
    result=apply_email_scope(f,path)
    assert RegisteredClient(result.clients[0],external=True).get_allowed_scope('openid email profile')=='openid email profile'
    assert RegisteredClient(result.clients[1],external=True).get_allowed_scope('openid email profile')=='openid profile'
    side.write_text(json.dumps([{'client_id':'oem','redirect_uri':peer.redirect_uris[0]}]))
    with pytest.raises(SettingsError):apply_email_scope(f,path)


@pytest.mark.parametrize('opt_in',[False,True])
def test_actual_signed_id_token_email_only_for_opted_in_client(opt_in):
    pair=Pair();node=pair.a
    try:
        c=node.federation.clients[0]
        if opt_in:node.federation=replace(node.federation,clients=(EmailScopeClient(c.client_id,c.client_secret_sha256,c.redirect_uris),));pair.rebuild(node)
        verifier,challenge=node.pkce()
        q={'client_id':c.client_id,'redirect_uri':c.redirect_uris[0],'response_type':'code','scope':'openid profile email','state':'test','nonce':'nonce','code_challenge':challenge,'code_challenge_method':'S256'}
        url=pair.source_callback(node,node.settings.issuer+'/oauth2/authorize?'+urlencode(q))
        code=parse_qs(urlsplit(url).query)['code'][0]
        r=node.app.test_client().post('/oauth2/token',base_url=node.settings.issuer,headers={'Authorization':'Basic '+base64.b64encode(('peer-client:'+SECRET).encode()).decode()},data={'grant_type':'authorization_code','code':code,'code_verifier':verifier,'redirect_uri':c.redirect_uris[0]})
        assert r.status_code==200
        keys=KeySet.import_key_set(pair.get(node,'/oauth2/jwks').json)
        claims=jwt.decode(r.json['id_token'],keys,algorithms=['RS256']).claims
        assert ('email' in claims)==opt_in
        assert ('email_verified' in claims)==opt_in
        if opt_in:assert claims['email']=='same@example.com' and claims['email_verified'] is True
    finally:pair.close()
