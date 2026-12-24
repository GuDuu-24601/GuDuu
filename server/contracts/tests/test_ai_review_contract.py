# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
import copy
import hashlib

import pytest

from guduu_contracts.ai_review import ReviewContractError, input_digest, validate_input, validate_result


@pytest.fixture
def source():
    return dict(version=1, task_revision='a'*32, plan_version='b'*32,
        goal='周會', acceptance='30分鐘', steps=[dict(title='議程', output='六段時間盒')],
        artifacts=[dict(id='c'*32, task_revision='a'*32, plan_version='b'*32,
            step_index=0, title='議程', content='3/10/5/6/4/2',
            sha256=hashlib.sha256(b'3/10/5/6/4/2').hexdigest())])


def result(source):
    return dict(version=1, input_digest=input_digest(source), summary='建議人工核對',
        findings=[dict(artifact_id='c'*32, step_index=0, severity='warning',
            issue='缺主持人', suggestion='補充負責人')])


def test_detached_round_trip_and_no_approval(source):
    checked = validate_input(source)
    checked['artifacts'][0]['title'] = 'changed'
    assert source['artifacts'][0]['title'] == '議程'
    actual = result(source)
    assert validate_result(actual, source) == actual
    actual['approved'] = True
    with pytest.raises(ReviewContractError):
        validate_result(actual, source)


@pytest.mark.parametrize('field,value', [('goal', 'new goal'), ('acceptance', 'new criteria'),
    ('task_revision', 'd'*32), ('plan_version', 'd'*32)])
def test_stale_result_rejected(source, field, value):
    old = result(source)
    source[field] = value
    if field.endswith('revision') or field == 'plan_version':
        source['artifacts'][0][field] = value
    with pytest.raises(ReviewContractError):
        validate_result(old, source)


@pytest.mark.parametrize('field,value', [('step_index', True), ('step_index', 1),
    ('artifact_id', 'd'*32), ('severity', 'approved')])
def test_invalid_references_and_verdicts(source, field, value):
    review = result(source)
    review['findings'][0][field] = value
    with pytest.raises(ReviewContractError):
        validate_result(review, source)


@pytest.mark.parametrize('mutation', ['missing', 'duplicate', 'hash', 'revision', 'large', 'secret'])
def test_invalid_delivery(source, mutation):
    item = source['artifacts'][0]
    if mutation == 'missing': source['artifacts'] = []
    if mutation == 'duplicate':
        source['steps'] *= 2
        second = copy.deepcopy(item)
        second['step_index'] = 1
        source['artifacts'].append(second)
    if mutation == 'hash': item['content'] = 'tampered'
    if mutation == 'revision': item['task_revision'] = 'd'*32
    if mutation == 'large': item['content'] = 'x'*10001
    if mutation == 'secret': source['token'] = 'NEVER-ECHO'
    with pytest.raises(ReviewContractError) as caught:
        validate_input(source)
    assert 'NEVER-ECHO' not in str(caught.value)


def test_zero_findings_is_only_advice_and_unicode_hash_is_stable(source):
    review = result(source)
    review['findings'] = []
    assert validate_result(review, source)['findings'] == []
    assert input_digest(source) == input_digest(dict(reversed(list(source.items()))))
    source['artifacts'][0]['title'] = '新標題'
    assert input_digest(source) != review['input_digest']
