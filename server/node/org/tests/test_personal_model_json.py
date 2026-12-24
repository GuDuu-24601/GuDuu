# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
import pytest
from guduu_node_org.personal_model_json import decode as _decode
from guduu_node_org.workspace_task_review import _decode as legacy_decode

@pytest.mark.parametrize('wrapper',['{}','```json\n{}\n```','```JSON\r\n{}\r\n```','```\n{}\n```'])
def test_complete_personal_model_json(wrapper):
    assert _decode(wrapper.format('{"action":"execute","plan":null}'))=={'action':'execute','plan':None}

@pytest.mark.parametrize('raw',[
    '```json\n{"action":"execute"}',
    'prose\n```json\n{}\n```',
    '```json\n{}\n```\nextra',
    '```json\n{}\n```\n```json\n{}\n```',
    '```json\n{"action":"reply","action":"execute"}\n```',
    '```json\n{"budget":NaN}\n```',
])
def test_never_extract_partial_or_ambiguous_decision(raw):
    with pytest.raises(ValueError):_decode(raw)

def test_legacy_callers_and_original_size_bound_remain_strict():
    with pytest.raises(ValueError):legacy_decode('```json\n{}\n```')
    with pytest.raises(ValueError):_decode('```json\n{}\n```',max_bytes=3)
