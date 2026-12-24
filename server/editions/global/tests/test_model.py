# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
import io
import json
import socket
from types import SimpleNamespace
from unittest.mock import Mock
import pytest
from guduu_edition_global.model import ChatModel, ModelFactory, ModelUnavailable
from guduu_editions.interfaces import Message


def transport(monkeypatch, payload=None, status=200, addresses=None):
    response=io.BytesIO(json.dumps(payload or {'choices':[{'finish_reason':'stop','message':{'content':'{"summary":"x"}'}}]}).encode())
    response.status=status
    response.isclosed=lambda:False
    response.getheader=lambda *args:'application/json'
    connection=Mock();connection.getresponse.return_value=response
    sock=Mock()
    monkeypatch.setattr('guduu_edition_global.model.socket.getaddrinfo',lambda *a,**k: addresses or [(socket.AF_INET,socket.SOCK_STREAM,6,'',('93.184.216.34',443))])
    monkeypatch.setattr('guduu_edition_global.model.socket.socket',lambda *a:sock)
    monkeypatch.setattr('guduu_edition_global.model.ssl.create_default_context',lambda:SimpleNamespace(wrap_socket=lambda raw,server_hostname:sock))
    monkeypatch.setattr('guduu_edition_global.model.http.client.HTTPSConnection',lambda *a,**k:connection)
    return connection,sock


def test_pins_validated_ip_and_sends_bounded_request_without_tools(monkeypatch):
    connection,sock=transport(monkeypatch)
    provider=ModelFactory(['https://model.example/v1'])('https://model.example/v1','chosen','fixture-key')
    assert provider.complete_with_tools([Message('user','goal')],[]).text=='{"summary":"x"}'
    sock.connect.assert_called_once_with(('93.184.216.34',443))
    args,kwargs=connection.request.call_args
    assert args==('POST','/v1/chat/completions')
    body=json.loads(kwargs['body'])
    assert body['model']=='chosen' and body['stream'] is False and 'tools' not in body
    assert kwargs['headers']['Authorization']=='Bearer fixture-key'
    assert provider._key==''
    connection.close.assert_called_once()


@pytest.mark.parametrize('ip',['127.0.0.1','10.0.0.2','169.254.169.254','::1','::ffff:127.0.0.1'])
def test_private_addresses_never_connect(monkeypatch,ip):
    connection,sock=transport(monkeypatch,addresses=[(socket.AF_INET,socket.SOCK_STREAM,6,'',(ip,443))])
    with pytest.raises(ModelUnavailable):ChatModel('https://model.example/v1','chosen','fixture-key').complete_with_tools([Message('user','goal')],[])
    sock.connect.assert_not_called();connection.request.assert_not_called()


@pytest.mark.parametrize('case',['redirect','tools','truncated','invalid','oversize','timeout'])
def test_response_failure_is_sanitized_and_never_retried(monkeypatch,case):
    payload={'choices':[{'finish_reason':'stop','message':{'content':'{}'}}]}
    if case=='tools':payload['choices'][0]['message']['tool_calls']=[{'name':'delete'}]
    if case=='truncated':payload['choices'][0]['finish_reason']='length'
    if case=='invalid':payload={'wrong':'shape'}
    if case=='oversize':payload['choices'][0]['message']['content']='x'*65536
    connection,_=transport(monkeypatch,payload,status=302 if case=='redirect' else 200)
    if case=='timeout':connection.getresponse.side_effect=TimeoutError('fixture-key upstream details')
    with pytest.raises(ModelUnavailable) as exc:ChatModel('https://model.example/v1','chosen','fixture-key').complete_with_tools([Message('user','goal')],[])
    assert str(exc.value)=='Model request unavailable'
    assert connection.request.call_count==1


def test_factory_requires_exact_operator_allowlist():
    with pytest.raises(ValueError):ModelFactory(['http://model.example'])
    with pytest.raises(ModelUnavailable):ModelFactory(['https://model.example/v1'])('https://other.example/v1','model','key')


def test_completed_response_may_close_socket_before_next_read(monkeypatch):
    connection,sock=transport(monkeypatch)
    response=connection.getresponse.return_value
    response.isclosed=lambda:response.tell()==len(response.getvalue())
    def settimeout(value):
        if response.isclosed():
            raise OSError('socket closed after complete HTTP response')
    sock.settimeout.side_effect=settimeout
    result=ChatModel('https://model.example/v1','chosen','fixture-key').complete_with_tools([Message('user','goal')],[])
    assert result.text=='{"summary":"x"}'
    connection.request.assert_called_once()

@pytest.mark.parametrize('valid',[True,False])
def test_supplier_usage_survives_response_validation_failure(monkeypatch,valid):
    usage={'prompt_tokens':10,'completion_tokens':2,'total_tokens':12 if valid else 13}
    transport(monkeypatch,payload={'usage':usage,'choices':[]})
    provider=ModelFactory(['https://model.example/v1'])('https://model.example/v1','chosen','fixture-key')
    with pytest.raises(ModelUnavailable):provider.complete_with_tools([Message('user','goal')],[])
    assert provider.reported_usage==(dict(input_tokens=10,output_tokens=2,total_tokens=12) if valid else None)


@pytest.mark.parametrize('content',[None,'','  \n'])
def test_empty_answer_is_not_success_but_reported_usage_is_preserved(monkeypatch,content):
    transport(monkeypatch,payload={'usage':{'prompt_tokens':50,'completion_tokens':94,'total_tokens':144},
        'choices':[{'finish_reason':'stop','message':{'content':content}}]})
    provider=ChatModel('https://model.example/v1','chosen','fixture-key')
    with pytest.raises(ModelUnavailable):provider.complete_with_tools([Message('user','goal')],[])
    assert provider.reported_usage==dict(input_tokens=50,output_tokens=94,total_tokens=144)
