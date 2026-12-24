# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
import io
import json
from urllib.error import HTTPError
from unittest.mock import patch
import pytest
from guduu_node_org.channel_ai_reply_source import personal_revision_generator
from guduu_node_org.service import OrgError


def test_cjk_context_is_not_expanded_past_transport_size():
    prompt=json.dumps({'latest':'中文任務'*1600},ensure_ascii=False)
    seen=[]
    receipt=dict(state='succeeded',text='{}',model='GuDuu',billing='reported',usage=dict(input_tokens=1,output_tokens=1,cached_input_tokens=0,total_tokens=2))
    class Opener:
        def open(self, request, timeout):
            seen.append(request)
            return io.BytesIO(json.dumps({'revision_generation':receipt}).encode())
    with patch('guduu_node_org.channel_ai_reply_source.build_opener',return_value=Opener()):
        result=personal_revision_generator('https://example.test',action='task_conversation_generate')('test-token','!room:test','$event','task','a'*32,prompt)
    body=seen[0].data
    assert json.loads(body)['prompt']==prompt
    assert len(body)<21000
    assert len(json.dumps(json.loads(body)).encode())>32000
    assert seen[0].get_header('Authorization')=='Bearer test-token'
    assert result==receipt


def test_upstream_status_has_safe_category_without_body():
    class Opener:
        def open(self,request,timeout):raise HTTPError(request.full_url,413,'private upstream text',{},io.BytesIO(b'secret'))
    with patch('guduu_node_org.channel_ai_reply_source.build_opener',return_value=Opener()):
        with pytest.raises(OrgError) as error:
            personal_revision_generator('https://example.test')('test-token','!room:test','$event','task','a'*32,'x')
    assert str(error.value)=='PERSONAL_REVISION_HTTP_413'


def test_pending_receipt_and_cached_only_request_cross_transport():
    receipt=dict(state='uncertain',text='',model='GuDuu',billing='reported',usage=dict(input_tokens=1,output_tokens=1,cached_input_tokens=0,total_tokens=2),authorization_pending=True)
    seen=[]
    class Opener:
        def open(self, request, timeout):
            seen.append(json.loads(request.data))
            return io.BytesIO(json.dumps({'revision_generation':receipt}).encode())
    with patch('guduu_node_org.channel_ai_reply_source.build_opener',return_value=Opener()):
        value=personal_revision_generator('https://example.test',action='task_conversation_generate')('token','!room:test','$event','task','a'*32,'same prompt',cached_only=True)
    assert value==receipt and seen[0]['cached_only'] is True


@pytest.mark.parametrize('action,billing,text,flag,valid', [
    ('task_agent_generate','reported','',True,True),
    ('task_conversation_generate','reported','',True,False),
    ('task_agent_generate','unknown','',True,False),
    ('task_agent_generate','reported','unsafe',True,False),
    ('task_agent_generate','reported','',False,False),
])
def test_selection_checkpoint_transport_is_strict(action,billing,text,flag,valid):
    receipt=dict(state='uncertain',text=text,model='',billing=billing,
        usage=dict(input_tokens=7,output_tokens=3,cached_input_tokens=0,total_tokens=10),selection_pending=flag)
    class Opener:
        def open(self,request,timeout):
            return io.BytesIO(json.dumps({'revision_generation':receipt}).encode())
    with patch('guduu_node_org.channel_ai_reply_source.build_opener',return_value=Opener()):
        call=lambda:personal_revision_generator('https://example.test',action=action)('token','!room:test','$event','task','a'*32,'same prompt')
        if valid:assert call()==receipt
        else:
            with pytest.raises(OrgError):call()
