# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Written regression cases; execution is delegated to the owner's verification."""
import hashlib
import pytest
from guduu_node_org.channel_ai_tool_registry import execute, validate
from guduu_node_org.channel_ai_agent_tools import ToolError


def call(name, arguments, data, content='', context=None):
    return execute({'name': name, 'arguments': arguments}, content, data,
                   read_context=lambda: ('revision-1', context or {}),
                   describe_channel=lambda: {'room': '!bound:example'})


def document():
    value = '預算 600 元。\n人數 20 人。\n議程保留。'
    return dict(id='a'*32, title='方案', content=value, kind='document',
                sha256=hashlib.sha256(value.encode()).hexdigest())


def test_patch_preserves_original_and_unrelated_sections():
    source = document(); data = {'references': [source], 'steps': []}
    receipt, revised = call('guduu.artifacts.patch',
        {'id': source['id'], 'sha256': source['sha256'], 'before': '600', 'title': '修訂方案'}, data, '450')
    assert source['content'] == '預算 600 元。\n人數 20 人。\n議程保留。'
    assert revised['content'] == '預算 450 元。\n人數 20 人。\n議程保留。'
    assert revised['parent'] == source['id'] and receipt['saved']


def test_stale_revision_cannot_produce_document():
    source = document()
    with pytest.raises(ToolError, match='artifact_version_changed'):
        call('guduu.artifacts.append', {'id': source['id'], 'sha256': '0'*64, 'title': '方案'},
             {'references': [source], 'steps': []}, '\n新要求')


def test_foreign_artifact_is_not_readable():
    with pytest.raises(ToolError, match='artifact_not_found'):
        call('guduu.artifacts.read', {'id': 'b'*32}, {'references': [document()], 'steps': []})


@pytest.mark.parametrize('arguments', [{'room': '!other:example'}, {'actor': 'someone'}, {'offset': True}])
def test_call_cannot_override_runtime_scope(arguments):
    with pytest.raises(ToolError):
        validate({'name': 'guduu.tools.list', 'arguments': arguments})


def test_skill_reader_does_not_accept_paths():
    with pytest.raises(ToolError, match='skill_not_available'):
        call('guduu.skills.read', {'name': '../credentials'}, {}, '')


def test_receipts_are_not_documents():
    data = {'steps': [{'tool': 'tool', 'artifact': dict(document(), kind='receipt')}]}
    result, _ = call('guduu.artifacts.list', {}, data)
    assert result['documents'] == []


def test_paginated_read_can_recover_full_long_document():
    source = document(); source['content'] = '甲'*9000
    source['sha256'] = hashlib.sha256(source['content'].encode()).hexdigest()
    data = {'references': [source], 'steps': []}; offset = 0; text = ''
    while offset is not None:
        result, _ = call('guduu.artifacts.read', {'id': source['id'], 'offset': offset}, data)
        text += result['text']; offset = result['next_offset']
    assert text == source['content']


def test_reference_reader_uses_effective_set_not_requested_id():
    context = {'knowledge': [{'id': 'enabled', 'source': 'project', 'title': '參考', 'content': '有效值'}]}
    with pytest.raises(ToolError, match='reference_not_available'):
        call('guduu.context.read', {'key': 'knowledge:project:disabled'}, {}, context=context)


def test_coding_tool_cannot_choose_another_actor_or_workspace():
    with pytest.raises(ToolError):
        validate({'name':'guduu.coding.terminal','arguments':{'command':'pwd','actor':'other','workspace':'other'}})


def test_coding_tool_requires_an_actual_connected_executor():
    with pytest.raises(ToolError,match='coding_not_connected'):
        call('guduu.coding.terminal',{'command':'pwd'}, {})


def test_temporary_utility_requires_coding_guidance_before_execution():
    calls = []
    with pytest.raises(ToolError, match='read_coding_skill_first'):
        execute({'name': 'guduu.coding.terminal', 'arguments': {'command': 'pwd'}}, '',
                {'loaded_skills': ['guduu-task']}, read_context=lambda: None,
                describe_channel=lambda: {}, coding=lambda *args: calls.append(args))
    assert calls == []
