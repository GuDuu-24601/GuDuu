# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
import json
import socket
from unittest.mock import Mock
import pytest
from guduu_edition_global.gateway_transport import GatewayTransport
from guduu_edition_global.model import ModelUnavailable
from test_model import transport


def setup(monkeypatch):
    conn,sock=transport(monkeypatch,payload={'state':'succeeded','plan':{}})
    response=conn.getresponse.return_value
    headers={'Content-Type':'application/json'}
    response.getheader=lambda key,default=None:headers.get(key,default)
    monkeypatch.setattr('guduu_edition_global.gateway_transport.threading.Timer',lambda *args:Mock())
    return conn,sock,response,headers


def test_gateway_has_no_bearer_or_cookie_and_pins_ip(monkeypatch):
    conn,sock,response,headers=setup(monkeypatch)
    result=GatewayTransport().post('https://gateway.example/api/ai-planning/v1',{'request':{'signature':'fixture'}})
    assert result['state']=='succeeded'
    sock.connect.assert_called_once_with(('93.184.216.34',443))
    args,kwargs=conn.request.call_args
    assert args==('POST','/api/ai-planning/v1') and conn.auto_open==0
    assert 'Authorization' not in kwargs['headers'] and 'Cookie' not in kwargs['headers']
    assert json.loads(kwargs['body'])=={'request':{'signature':'fixture'}}

def test_response_can_use_remaining_deadline_after_ten_seconds(monkeypatch):
    conn,sock,response,_=setup(monkeypatch)
    now=[0]
    monkeypatch.setattr('guduu_edition_global.gateway_transport.time.monotonic',lambda:now[0])
    def headers():
        assert sock.settimeout.call_args.args[0]==30
        now[0]=11
        return response
    conn.getresponse.side_effect=headers
    assert GatewayTransport().post('https://gateway.example/api/ai-document/v1',{})['state']=='succeeded'
    assert sock.settimeout.call_args_list[0].args[0]==10
    assert sock.settimeout.call_args.args[0]==19
    conn.request.assert_called_once()


@pytest.mark.parametrize('case',['redirect','compressed','length','short','timeout','private','oversize','duplicate'])
def test_gateway_transport_rejects_unsafe_or_unknown_result_without_retry(monkeypatch,case):
    conn,sock,response,headers=setup(monkeypatch)
    if case=='redirect':response.status=302
    elif case=='compressed':headers['Content-Encoding']='gzip'
    elif case=='length':headers['Content-Length']='999999'
    elif case=='short':headers['Content-Length']='1000'
    elif case=='timeout':conn.getresponse.side_effect=TimeoutError('private body')
    elif case=='private':monkeypatch.setattr('guduu_edition_global.gateway_transport.socket.getaddrinfo',lambda *a,**k:[(socket.AF_INET,socket.SOCK_STREAM,6,'',('127.0.0.1',443))])
    else:
        response.seek(0);response.truncate()
        response.write(b' '*65537 if case=='oversize' else b'{"a":1,"a":2}')
        response.seek(0)
    with pytest.raises(ModelUnavailable) as caught:
        GatewayTransport().post('https://gateway.example/api/ai-planning/v1',{})
    assert str(caught.value)=='Model request unavailable'
    assert conn.request.call_count==(0 if case=='private' else 1)

@pytest.mark.parametrize('usage',[None,{'input_tokens':4,'output_tokens':2,'total_tokens':6}, {'input_tokens':True,'output_tokens':2,'total_tokens':3}])
def test_optional_usage_header_is_bounded_and_validated(monkeypatch,usage):
    conn,sock,response,headers=setup(monkeypatch)
    headers['X-GuDuu-AI-Usage-V1']=json.dumps(usage)
    result,actual=GatewayTransport().post_with_usage('https://gateway.example/api/ai-document/v1',{})
    assert result['state']=='succeeded'
    assert actual==(usage if usage and type(usage['input_tokens']) is int else None)
    assert conn.request.call_args.kwargs['headers']['X-GuDuu-AI-Usage']=='1'
