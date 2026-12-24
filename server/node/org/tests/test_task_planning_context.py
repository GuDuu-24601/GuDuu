# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Both English character limits and multibyte transport limits apply to selection."""
import copy,json
import pytest
from guduu_node_org.channel_ai_natural import planning_prompt
from guduu_node_org.service import OrgError


def base():
    return dict(latest='Correct Days 3–7; preserve the original.',latest_plan={'id':'current','acceptance':'Compare every day'},
                execution={'turn_id':'run','state':'stopped'},history=[],channel_history=[],delivery={'artifacts':[]})


@pytest.mark.parametrize('text',['x'*18000,'中'*8000])
def test_history_is_selected_under_both_limits_without_changing_stored_data(text):
    data=base();data['history']=[{'text':text},{'text':'recent history'}];before=copy.deepcopy(data)
    prompt=planning_prompt(data);sent=json.loads(prompt)
    assert len(prompt)<=16000 and len(prompt.encode())<=21000
    assert sent['history']==[{'text':'recent history'}]
    assert sent['selection']['history_omitted']==1
    for field in ['latest','latest_plan','execution']:assert sent[field]==before[field]
    assert data==before


def test_channel_history_then_previews_are_optional_but_current_request_is_not():
    data=base();data['channel_history']=[{'text':'x'*18000}]
    data['delivery']['artifacts']=[{'id':'old','preview':'x'*17000}]
    before=copy.deepcopy(data);sent=json.loads(planning_prompt(data))
    assert sent['selection']=={'history_omitted':0,'channel_messages_omitted':1,'artifact_previews_omitted':1}
    assert sent['latest']==data['latest'] and data==before


def test_required_context_too_large_fails_without_truncation_or_dispatch():
    data=base();data['latest_plan']['acceptance']='x'*16000
    before=copy.deepcopy(data)
    with pytest.raises(OrgError) as error:planning_prompt(data)
    assert error.value.code=='TASK_RUN_CONTEXT_LIMIT' and data==before


def test_small_history_is_kept_completely():
    data=base();data['history']=[{'text':'prior instruction'}]
    sent=json.loads(planning_prompt(data))
    assert sent['history']==data['history']
    assert not any(sent['selection'].values())


def test_resume_targets_execution_when_newer_proposal_exists():
    data = base()
    data['execution'].update(state='waiting', can_continue=True)
    data['delivery']['approved_plan'] = {'goal': 'Save a child document'}
    sent = json.loads(planning_prompt(data))
    resume = sent['resume_existing']
    assert (resume['action'], resume['target'], resume['plan']) == ('continue', 'run', None)
    assert sent['latest_plan']['id'] == 'current'
    assert sent['delivery']['approved_plan'] == data['delivery']['approved_plan']
    data['execution']['can_continue'] = False
    assert 'resume_existing' not in json.loads(planning_prompt(data))
