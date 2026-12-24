# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
from flask import Flask
import pytest
from guduu_node_identity.node_discovery import mount, validate
from guduu_node_identity.settings import SettingsError


def config():
    return dict(version=1, node_id='node-one', name='Team One', origin='https://node.example',
                homeserver='https://node.example', authorization_origin='https://node.example',
                oauth_clients={'https://shell.example': '01JB0000000000000000000WEB'}, capabilities=['matrix', 'workspace'])


@pytest.mark.parametrize('field,value', [('version', 2), ('node_id', '../x'), ('origin', 'http://private.example'),
    ('homeserver', 'https://u:p@example.com'), ('authorization_origin', 'https://example.com/path'),
    ('capabilities', ['admin']), ('oauth_clients', {'*':'invalid'})])
def test_discovery_fails_closed(field, value):
    data = config(); data[field] = value
    with pytest.raises(SettingsError): validate(data)


def test_explicit_discovery_and_cors():
    app = Flask(__name__); mount(app, config()); client = app.test_client()
    reply = client.get('/.well-known/guduu-node')
    assert reply.json == config()
    assert reply.headers['Access-Control-Allow-Origin'] == '*'
    assert reply.headers['Cache-Control'] == 'no-store'
    headers = {'Origin':'https://shell.example', 'Access-Control-Request-Method':'POST', 'Access-Control-Request-Headers':'Authorization, Content-Type'}
    reply = client.options('/organizations/api/v1/workspace', headers=headers)
    assert reply.status_code == 204
    upload = client.options('/organizations/api/v1/workspace/files', headers={**headers, 'Access-Control-Request-Headers':'Authorization, Content-Type, X-GuDuu-Filename'})
    assert upload.status_code == 204
    assert reply.headers['Access-Control-Allow-Origin'] == 'https://shell.example'
    assert 'Access-Control-Allow-Credentials' not in reply.headers
    for key, value in [('Origin','https://attacker.example'), ('Access-Control-Request-Method','DELETE'), ('Access-Control-Request-Headers','X-Override')]:
        reply = client.options('/organizations/api/v1/workspace', headers={**headers,key:value})
        assert reply.status_code == 403
    assert client.get('/login',headers={'Origin':'https://shell.example'}).headers.get('Access-Control-Allow-Origin') is None


def test_cross_server_endpoints_cannot_borrow_another_nodes_login():
    data = config(); data['homeserver'] = 'https://victim.example'
    with pytest.raises(SettingsError): validate(data)
    data = config(); data['authorization_origin'] = 'https://victim.example'
    with pytest.raises(SettingsError): validate(data)






def test_application_manifest_is_same_node_and_does_not_grant_capabilities():
    data = config()
    app = dict(id='tasks', name='Tasks', kind='app', path='/apps/tasks', capability='workspace')
    data['applications'] = [app]
    assert validate(data)['applications'] == [app]
    for mutation in ({'path': 'https://other.example/apps/tasks'}, {'path': '//other.example'},
                     {'path': '/apps/../oauth2/token'}, {'path': '/apps/%2e%2e'},
                     {'capability': 'admin'}, {'kind': 'script'}, {'name': '<script>\x00'}):
        data['applications'] = [{**app, **mutation}]
        with pytest.raises(SettingsError):
            validate(data)
    data['applications'] = [app, app]
    with pytest.raises(SettingsError):
        validate(data)


def test_optional_identity_management_origin_rejects_paths_and_credentials():
    assert validate({**config(), 'identity_origin':'https://id.example'})['identity_origin'] == 'https://id.example'
    for url in ('https://id.example/path', 'https://user:secret@id.example', 'javascript:alert(1)'):
        with pytest.raises(SettingsError): validate({**config(), 'identity_origin':url})
