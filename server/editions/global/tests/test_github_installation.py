# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
import base64
import copy
import json
from datetime import datetime, timezone
import pytest
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from guduu_edition_global.github_installation import InstallationToken, PERMISSIONS
from guduu_edition_global.github_delivery import GitHubTarget, DeliveryUnavailable

@pytest.fixture
def fixture(tmp_path):
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    path = tmp_path/'app.pem'
    path.write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
    path.chmod(0o600)
    config = dict(app_id=10, installation_id=20, private_key_file=str(path))
    now = [1791504000]; calls = []
    result = dict(token='test_installation_token', expires_at=datetime.fromtimestamp(now[0]+3600, timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ'), permissions={**PERMISSIONS, 'metadata':'read'}, repositories=[dict(id=30, private=True)])
    def request(method, endpoint, data, jwt):
        calls.append((method, endpoint, data))
        head, payload, signature = jwt.split('.')
        decode = lambda s: base64.urlsafe_b64decode(s+'='*(-len(s)%4))
        key.public_key().verify(decode(signature), (head+'.'+payload).encode(), padding.PKCS1v15(), hashes.SHA256())
        assert json.loads(decode(payload)) == dict(iat=now[0]-60, exp=now[0]+540, iss='10')
        return copy.deepcopy(result)
    token = InstallationToken(config, 30, request=request, clock=lambda:now[0])
    return token, result, now, calls, config

def test_exact_repository_permissions_signed_jwt_and_memory_cache(fixture):
    token, result, now, calls, _ = fixture
    assert token() == result['token'] == token()
    assert calls == [('POST', '/app/installations/20/access_tokens', {'repository_ids':[30], 'permissions':PERMISSIONS})]
    now[0] += 3541
    result['expires_at'] = datetime.fromtimestamp(now[0]+3600, timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')
    assert token() == result['token'] and len(calls) == 2

@pytest.mark.parametrize('change', [
    {'repositories':[]}, {'repositories':[{'id':31,'private':True}]},
    {'repositories':[{'id':30,'private':True},{'id':31,'private':True}]},
    {'repositories':[{'id':30,'private':False}]},
    {'permissions':{**PERMISSIONS,'administration':'write'}},
    {'permissions':{'contents':'read','pull_requests':'write'}},
    {'expires_at':'2099-01-01T00:00:00Z'}, {'expires_at':'2020-01-01T00:00:00Z'},
    {'token':'bad\nheader'},
])
def test_unproven_scope_or_expiry_never_returns_or_caches_token(fixture, change):
    token,result,_,calls,_ = fixture;result.update(change)
    with pytest.raises(DeliveryUnavailable): token()
    assert token._token == '' and len(calls) == 1

def test_refresh_failure_does_not_reuse_old_token(fixture):
    token,result,now,calls,_=fixture;token();now[0]+=3541
    result['permissions']['administration']='write'
    with pytest.raises(DeliveryUnavailable):token()
    assert token._token == ''

def test_target_accepts_exactly_one_authentication_source(fixture):
    _,_,_,_,app=fixture
    config=dict(id='github',repository='example/private',repository_id=30,base_branch='main',branch_prefix='guduu',version='v1',github_app=app)
    target=GitHubTarget(config)
    assert 'github_app' not in target.describe() and 'private_key_file' not in repr(target.describe())
    with pytest.raises(ValueError):GitHubTarget({**config,'token_file':'/secret'})
    with pytest.raises(ValueError):InstallationToken({**app,'installation_id':True},30)

@pytest.mark.parametrize('value', ['test.token-with_opaque-format', 'bad\rheader', 'bad header', 'bad\x00header', ''])
def test_opaque_header_safe_token_formats(fixture, value):
    token, result, _, _, _ = fixture
    result['token'] = value
    if value == 'test.token-with_opaque-format':
        assert token() == value
    else:
        with pytest.raises(DeliveryUnavailable):
            token()
        assert token._token == ''
