# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
import uuid
import pytest
from guduu_node_org.service import OrgError
from test_channel_ai_conversation import conversation, send
from test_channel_ai_context import save
from workspace_fixtures import personal
from workspace_fixtures import direct
from test_workspace import linked


def view(f, kind='rules'):
 c,p,*_=f
 return c.context.resources.read('test-token',p[1],p[1],kind)
def act(f,action,data,kind='rules',revision=None):
 c,p,*_=f
 return c.context.resources.mutate('test-token',p[1],p[1],kind,view(f,kind)['revision'] if revision is None else revision,action,data)
def post(f,kind='rules'):
 return act(f,'upsert',dict(id=uuid.uuid4().hex,title='Synthetic rule',content='Answer with code PAPER-57',enabled=True,images=[]),kind)['posts'][-1]
def invite_guest(f):
 c,p,*_=f
 p[3][0]=p[5][1];guest=view(f)['actor'];p[3][0]=p[5][0]
 act(f,'invite',{'actor':guest});p[3][0]=p[5][1]
 return guest,view(f)['collaborators'][0]['id']

def test_invitation_acceptance_resource_scope_and_revocation(conversation):
 c,p,*_=conversation
 guest,inv=invite_guest(conversation)
 assert not view(conversation)['can_edit']
 with pytest.raises(OrgError,match='FORBIDDEN'):post(conversation)
 accepted=act(conversation,'accept',{'id':inv})
 assert accepted['can_edit'] and not accepted['can_manage']
 assert not view(conversation,'knowledge')['can_edit']
 post(conversation)
 with pytest.raises(OrgError,match='FORBIDDEN'):save(conversation,rules='Not allowed')
 with pytest.raises(OrgError,match='FORBIDDEN'):act(conversation,'invite',{'actor':guest})
 p[3][0]=p[5][0];act(conversation,'revoke',{'actor':guest});p[3][0]=p[5][1]
 assert not view(conversation)['can_edit']
 with pytest.raises(OrgError,match='FORBIDDEN'):post(conversation)
 with pytest.raises(OrgError,match='FORBIDDEN'):act(conversation,'accept',{'id':inv})

def test_disabled_rule_removed_from_provider_and_history(conversation):
 c,p,calls,_=conversation
 rule=post(conversation);send(conversation)
 assert 'PAPER-57' in calls[-1][-1].content
 act(conversation,'toggle',{'id':rule['id'],'enabled':False});send(conversation)
 assert 'PAPER-57' not in str(calls[-1])
 assert len(calls[-1])==2
 assert not view(conversation)['posts'][0]['enabled']
 act(conversation,'toggle',{'id':rule['id'],'enabled':True});send(conversation)
 assert 'PAPER-57' in calls[-1][-1].content

def test_membership_generation_invalidates_accepted_invitation(conversation):
 c,p,*_=conversation
 guest,inv=invite_guest(conversation);act(conversation,'accept',{'id':inv})
 p[2][4]['event_id']='$rejoined-resource'
 assert not view(conversation)['can_edit']

def test_conflict_legacy_preservation_comments_not_ai(conversation):
 c,p,*_=conversation
 save(conversation,'space',member_rules='Existing rules',rules='Private legacy rule')
 revision=view(conversation)['revision'];rule=post(conversation)
 with pytest.raises(OrgError,match='TASK_CHANGED'):act(conversation,'toggle',{'id':rule['id'],'enabled':False},revision=revision)
 before=c.context.read('test-token',p[1],p[1],'project')['effective']
 act(conversation,'comment',{'id':rule['id'],'comment_id':uuid.uuid4().hex,'content':'Not an AI rule'})
 assert before==c.context.read('test-token',p[1],p[1],'project')['effective']
 save(conversation,'space',rules='Updated private rule')
 assert view(conversation)['posts'][0]['content']==rule['content']
 legacy=c.context.read('test-token',p[1],p[1],'welcome')
 assert legacy['data']['member_rules']=='Existing rules'
 assert '_resources' not in legacy['data']

def test_decline_never_grants_edit(conversation):
 guest,inv=invite_guest(conversation);act(conversation,'decline',{'id':inv})
 assert not view(conversation)['can_edit']
 with pytest.raises(OrgError,match='FORBIDDEN'):act(conversation,'accept',{'id':inv})

def test_private_images_require_accepted_editor_and_published_binding(conversation):
 c,p,*_=conversation
 images=c.context.resource_images
 iid=uuid.uuid4().hex
 raw=b'\x89PNG\r\n\x1a\n'+b'synthetic-test'
 images.upload('test-token',p[1],p[1],iid,'test.png',raw)
 p[3][0]=p[5][1]
 with pytest.raises(OrgError,match='FORBIDDEN'):images.download('test-token',p[1],p[1],iid)
 with pytest.raises(OrgError,match='FORBIDDEN'):images.upload('test-token',p[1],p[1],uuid.uuid4().hex,'test.png',raw)
 p[3][0]=p[5][0]
 act(conversation,'upsert',dict(id=uuid.uuid4().hex,title='Illustrated article',content='Visible to members',images=[iid],enabled=False),'knowledge')
 p[3][0]=p[5][1]
 assert images.download('test-token',p[1],p[1],iid)[0]==raw
 with pytest.raises(OrgError):images.upload('test-token',p[1],p[1],uuid.uuid4().hex,'x.svg',b'<svg/>')


def test_resources_http_auth_and_origin(conversation):
 from flask import Flask
 from types import SimpleNamespace
 from guduu_node_org.channel_ai_web import blueprint
 c,p,*_=conversation
 app=Flask(__name__);app.register_blueprint(blueprint(SimpleNamespace(conversation=c),{'https://app.test'}));client=app.test_client()
 path='/organizations/api/v1/workspace/space-resources';query=dict(room_id=p[1],channel=p[1],kind='rules')
 assert client.get(path,query_string=query).status_code==401
 headers={'Authorization':'Bearer test-token','Origin':'https://evil.test'}
 assert client.get(path,query_string=query,headers=headers).status_code==403
 headers['Origin']='https://app.test'
 response=client.get(path,query_string=query,headers=headers)
 assert response.status_code==200 and response.headers['Cache-Control']=='no-store'
 assert client.post(path,headers=headers,json={'action':'accept'}).status_code==400

def test_disable_during_model_request_discards_old_rule_result(conversation):
 c,p,calls,_=conversation
 rule=post(conversation)
 complete=c.models.provider().complete_with_tools
 def changed(messages,tools):
  act(conversation,'toggle',{'id':rule['id'],'enabled':False})
  return complete(messages,tools)
 c.models.provider=lambda *a:type('Provider',(),{'complete_with_tools':staticmethod(changed)})()
 assert send(conversation)['turns'][-1]['status']=='discarded'
