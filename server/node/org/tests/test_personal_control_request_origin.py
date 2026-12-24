# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Internal transport must preserve the configured public request origin."""
import json
from types import SimpleNamespace
import pytest
from guduu_node_org import channel_ai_reply_source as source
from guduu_node_org import channel_ai_task_control as control

TRANSPORT = 'http://guduu-personal-api:8095'
PUBLIC = 'https://app.guduu.co'

@pytest.mark.parametrize('kind', ['directory','publish','generate','task_generate','agent_generate','coding','budget','control'])
def test_internal_requests_keep_public_origin_and_original_bearer(monkeypatch, kind):
    monkeypatch.setenv('GUDUU_PERSONAL_CONTROL_REQUEST_ORIGIN', PUBLIC)
    captured = []
    class Response:
        def __enter__(self): return self
        def __exit__(self,*args): pass
        def read(self, limit):
            return json.dumps({'channel_connection':{'room':'!test'},'channel_identities':[],
                'event_id':'$result','revision_generation':{'state':'uncertain','text':'','model':'GuDuu','billing':'not_sent','usage':None},
                'agent_budget':{'generation':'a'*32,'quote':None,'confirmed':False},
                'room':'!test','task_lifecycle':None}).encode()
    def open_request(request,timeout):
        captured.append(request)
        # Matches the personal API's existing Origin gate; no relaxation.
        assert request.get_header('Origin') == PUBLIC
        return Response()
    monkeypatch.setattr(source,'build_opener',lambda *a:SimpleNamespace(open=open_request))
    monkeypatch.setattr(control,'build_opener',lambda *a:SimpleNamespace(open=open_request))
    if kind=='directory': source.directory_reader(TRANSPORT)('fixture','!test')
    elif kind=='publish': source.publisher(TRANSPORT)('fixture','!test','$e','a'*32,'text','previous')
    elif kind in ('generate','task_generate','agent_generate'):
        action={'generate':'reply_revision_generate','task_generate':'task_conversation_generate','agent_generate':'task_agent_generate'}[kind]
        source.personal_revision_generator(TRANSPORT,action=action)('fixture','!test','$e','task','a'*32,'prompt')
    elif kind=='coding': source.personal_coding_client(TRANSPORT)('fixture','!test','a'*32,'inspect',{})
    elif kind=='budget': source.personal_agent_budget(TRANSPORT)('fixture','a'*32,'status')
    else: control.personal_control_reader(TRANSPORT)('fixture','!test')
    assert len(captured)==1
    assert captured[0].full_url==TRANSPORT+'/personal-ai/api/v1/chat'
    assert captured[0].get_header('Authorization')=='Bearer fixture'
    assert captured[0].get_method()=='POST'

@pytest.mark.parametrize('bad',['http://app.test','https://user:pass@app.test','https://app.test/path','https://app.test?x=1','https://app.test#x','https://app.test\n',''])
def test_invalid_operator_origins_fail_closed(monkeypatch,bad):
    monkeypatch.setenv('GUDUU_PERSONAL_CONTROL_REQUEST_ORIGIN',bad)
    with pytest.raises(ValueError):source.directory_reader(TRANSPORT)
    with pytest.raises(ValueError):control.personal_control_reader(TRANSPORT)

def test_unconfigured_origin_preserves_existing_deployments(monkeypatch):
    monkeypatch.delenv('GUDUU_PERSONAL_CONTROL_REQUEST_ORIGIN',raising=False)
    monkeypatch.delenv('GUDUU_IDENTITY_CONFIG',raising=False)
    assert control.configured_request_origin(PUBLIC)==PUBLIC
    assert control.configured_request_origin(TRANSPORT)==TRANSPORT

@pytest.mark.parametrize('matches',[True,False])
def test_existing_trusted_node_config_separates_origin_without_runtime_changes(monkeypatch,tmp_path,matches):
    monkeypatch.delenv('GUDUU_PERSONAL_CONTROL_REQUEST_ORIGIN',raising=False)
    config=tmp_path/'node.json'
    config.write_text(json.dumps({'personal_workspace':{'personal_origin':TRANSPORT if matches else 'http://other:8095'},'web_client_url':PUBLIC}))
    monkeypatch.setenv('GUDUU_IDENTITY_CONFIG',str(config))
    assert control.configured_request_origin(TRANSPORT)==(PUBLIC if matches else TRANSPORT)

def test_malformed_trusted_config_fails_closed(monkeypatch,tmp_path):
    monkeypatch.delenv('GUDUU_PERSONAL_CONTROL_REQUEST_ORIGIN',raising=False)
    config=tmp_path/'node.json';config.write_text('invalid')
    monkeypatch.setenv('GUDUU_IDENTITY_CONFIG',str(config))
    with pytest.raises(ValueError):source.directory_reader(TRANSPORT)

@pytest.mark.parametrize('busy',[True,False,None,'true',1])
def test_control_propagates_only_valid_foreground_state(monkeypatch,busy):
    from guduu_node_org.service import OrgError
    monkeypatch.setenv('GUDUU_PERSONAL_CONTROL_REQUEST_ORIGIN',PUBLIC)
    class Response:
        def __enter__(self):return self
        def __exit__(self,*args):pass
        def read(self,limit):return json.dumps({'room':'!test','task_lifecycle':None,'foreground_busy':busy}).encode()
    monkeypatch.setattr(control,'build_opener',lambda *a:SimpleNamespace(open=lambda *a,**kw:Response()))
    if type(busy) is bool:
        assert control.personal_control_reader(TRANSPORT)('token','!test')['foreground_busy'] is busy
    else:
        with pytest.raises(OrgError):control.personal_control_reader(TRANSPORT)('token','!test')
