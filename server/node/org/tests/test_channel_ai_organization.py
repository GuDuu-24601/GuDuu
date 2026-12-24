# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
import json
import uuid
from types import SimpleNamespace
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
import pytest
from guduu_editions.interfaces import TurnResult
from guduu_node_org.channel_ai_authority import ChannelAIAuthority
from guduu_node_org.channel_ai_conversation import ChannelAIConversation
from guduu_node_org.channel_ai_execution import ChannelAIExecution
from guduu_node_org.channel_ai_contract import digest
from guduu_node_org.channel_ai_schema import install_schema
from guduu_node_org.workspace_task_planner import WorkspaceTaskPlanner
from guduu_node_org.workspace_task_run import WorkspaceTaskRun
from guduu_node_org.service import OrgError
from test_workspace_channel_task import task
from test_workspace_channel_archive import archive
from test_workspace import linked


@pytest.mark.parametrize('singleton', [False, True])
def test_organization_conversation_requires_independent_reviewer_and_delivers_real_draft(task, singleton):
    tasks, channel, child, linked, _, definition = task
    if singleton:
        linked[1][4]['content']['membership'] = 'leave'
        definition['reviewer'] = definition['owner']
    authority=ChannelAIAuthority(tasks)
    plan=dict(goal='Brief',acceptance='One paragraph',summary='Draft',steps=[dict(title='Draft',output='A paragraph')],questions=[])
    model=SimpleNamespace(complete_with_tools=lambda *_:TurnResult(text=json.dumps(dict(reply='Review this plan',plan=plan))))
    models=SimpleNamespace(settings=lambda *a: SimpleNamespace(weekly_usage=None), options=lambda *_:[dict(id='fixture',name='Fixture')],select=lambda *_:dict(revision='a'*32),provider=lambda *_:model)
    conversation=ChannelAIConversation(authority,models,AESGCM(b'x'*32),clock=lambda:1800000000)
    install_schema(conversation.engine)
    room=linked[5]
    reply=conversation.send('test-token',room,channel,'',uuid.uuid4().hex,'Draft a brief','fixture')
    turn=reply['turns'][0]
    assert not reply['personal']
    selection=dict(mode='platform', model='fixture', revision='a'*32)
    settings=SimpleNamespace(document_selection=lambda *_:selection, document_provider=lambda *_:SimpleNamespace(complete_with_tools=lambda *_:TurnResult(text=json.dumps(dict(title='Brief',content='Generated document')))),document_choice=lambda *_:None,planning_choice=lambda *_:None,planning_options=lambda *_:[dict(id='fixture',name='Fixture')],_selected_row=lambda *a,**k:selection,metered=lambda conn,provider,*a,**k:provider)
    runner=WorkspaceTaskRun(WorkspaceTaskPlanner(tasks,settings))
    bridge=ChannelAIExecution(conversation,runner,None)
    if not singleton:
        with pytest.raises(OrgError,match='TASK_INDEPENDENT_REVIEWER'):
            bridge.confirm('test-token',room,channel,turn['id'],digest(plan),definition['owner'])
    bridge.confirm('test-token',room,channel,turn['id'],digest(plan),definition['reviewer'])
    assert bridge.advance('test-token',room,channel,turn['id'])['run']['steps'][0]['artifact']['content']=='Generated document'
    delivery = bridge.read('test-token', room, channel, turn['id'])
    if not singleton:
        with pytest.raises(OrgError, match='FORBIDDEN'):
            bridge.accept('test-token', room, channel, turn['id'], delivery['task_revision'])
    linked[2][0]=linked[4](definition['reviewer'])
    assert bridge.accept('test-token', room, channel, turn['id'], delivery['task_revision'])['state'] == 'accepted'
    assert conversation.read('test-token',room,channel)['turns'][0]['result']['reply']=='Review this plan'
    with pytest.raises(OrgError): bridge.advance('test-token',room,channel,turn['id'])

    linked[2][0] = linked[4](definition['owner'])
    current = conversation.read('test-token', room, channel)
    revised = conversation.send('test-token', room, channel, current['revision'], uuid.uuid4().hex,
        'Revise the brief to be shorter', 'fixture')['turns'][-1]
    bridge.confirm('test-token', room, channel, revised['id'], digest(plan), definition['reviewer'])
    delivery = bridge.advance('test-token', room, channel, revised['id'])
    assert delivery['state'] == 'delivered'
    linked[2][0] = linked[4](definition['reviewer'])
    assert bridge.accept('test-token', room, channel, revised['id'], delivery['task_revision'])['state'] == 'accepted'
