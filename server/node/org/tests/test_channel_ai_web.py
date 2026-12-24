# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
from flask import Flask
from unittest.mock import Mock
from guduu_node_org.channel_ai_web import blueprint


def test_http_origin_consent_and_shape_do_not_call_service():
    service=Mock(); service.read.return_value={'turns': []}
    app=Flask(__name__); app.register_blueprint(blueprint(service, {'https://app.test'})); client=app.test_client()
    path='/organizations/api/v1/workspace/channel-ai'
    headers={'Authorization':'Bearer fixture','Origin':'https://app.test'}
    assert client.get(path,query_string={'room_id':'!x:test','channel':'!x:test'},headers=headers).status_code==200
    service.read.assert_called_once_with('fixture','!x:test','!x:test',None)
    assert client.get(path).status_code==401
    body=dict(room_id='!x:test',channel='!x:test',action='advance',turn_id='a'*32,consent=True)
    assert client.post(path,json=body,headers={**headers,'Origin':'https://evil.test'}).status_code==403
    assert client.post(path,json={**body,'consent':False},headers=headers).status_code==400
    assert client.post(path,json={**body,'shell':'run'},headers=headers).status_code==400
    service.advance.assert_not_called()


def test_accept_requires_exact_delivery_revision_and_explicit_consent():
    service = Mock(); service.accept.return_value = {'execution': {'state': 'accepted'}}
    app = Flask(__name__); app.register_blueprint(blueprint(service, {'https://app.test'}))
    client = app.test_client(); headers = {'Authorization': 'Bearer fixture', 'Origin': 'https://app.test'}
    body = dict(room_id='!x:test', channel='!x:test', action='accept', turn_id='a'*32, task_revision='b'*32, consent=True)
    path = '/organizations/api/v1/workspace/channel-ai'
    assert client.post(path, json={**body, 'consent': False}, headers=headers).status_code == 400
    assert client.post(path, json={k:v for k,v in body.items() if k != 'task_revision'}, headers=headers).status_code == 400
    service.accept.assert_not_called()
    assert client.post(path, json=body, headers=headers).status_code == 200
    service.accept.assert_called_once_with('fixture', '!x:test', '!x:test', 'a'*32, 'b'*32)


def test_historical_read_validates_source_and_never_dispatches():
    service = Mock(); service.read.return_value = {'turns': []}
    app = Flask(__name__); app.register_blueprint(blueprint(service, {'https://app.test'}))
    client = app.test_client(); headers = {'Authorization': 'Bearer fixture'}
    path = '/organizations/api/v1/workspace/channel-ai'
    query = {'room_id': '!x:test', 'channel': '!x:test', 'source_turn': 'a'*32}
    assert client.get(path, query_string=query, headers=headers).status_code == 200
    service.read.assert_called_once_with('fixture', '!x:test', '!x:test', 'a'*32)
    service.read.reset_mock()
    for source in ('', 'wrong', 'A'*32):
        assert client.get(path, query_string={**query, 'source_turn': source}, headers=headers).status_code == 400
    service.read.assert_not_called()
    service.advance.assert_not_called()
