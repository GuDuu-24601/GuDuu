# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Candidate v1 review data only; not a permit, model adapter or human approval.

Callers must supply authorized, complete persisted deliveries, verify current
membership and reserve an independently authorized review before inference.
"""
import hashlib
import json
import re

MAX_BYTES = 360000


class ReviewContractError(ValueError):
    def __init__(self):
        super().__init__('Invalid AI review data')


def _keys(value, names):
    if type(value) is not dict or set(value) != set(names.split()):
        raise ReviewContractError()


def _text(value, limit):
    if (type(value) is not str or not value.strip() or len(value) > limit or
            re.search(r'[\x00-\x08\x0b-\x1f\x7f\ud800-\udfff]', value)):
        raise ReviewContractError()


def _id(value, length=32):
    if type(value) is not str or not re.fullmatch('[a-f0-9]{%d}' % length, value):
        raise ReviewContractError()


def _raw(value):
    try:
        raw = json.dumps(value, ensure_ascii=False, sort_keys=True,
                         separators=(',', ':'), allow_nan=False).encode('utf-8')
        if len(raw) > MAX_BYTES:
            raise ReviewContractError()
        return raw
    except (TypeError, ValueError, UnicodeError, RecursionError):
        raise ReviewContractError() from None


def validate_input(value):
    """Detached complete plan/delivery snapshot; never silently truncate files."""
    _keys(value, 'version task_revision plan_version goal acceptance steps artifacts')
    if type(value['version']) is not int or value['version'] != 1:
        raise ReviewContractError()
    for name in ('task_revision', 'plan_version'):
        _id(value[name])
    for name in ('goal', 'acceptance'):
        _text(value[name], 4000)
    steps, artifacts = value['steps'], value['artifacts']
    if (type(steps) is not list or not 1 <= len(steps) <= 8 or
            type(artifacts) is not list or len(artifacts) != len(steps)):
        raise ReviewContractError()
    seen = set()
    for index, (step, artifact) in enumerate(zip(steps, artifacts)):
        _keys(step, 'title output')
        _text(step['title'], 200)
        _text(step['output'], 2000)
        _keys(artifact, 'id task_revision plan_version step_index title content sha256')
        _id(artifact['id'])
        _id(artifact['sha256'], 64)
        if (artifact['id'] in seen or type(artifact['step_index']) is not int or
                artifact['step_index'] != index or
                any(artifact[k] != value[k] for k in ('task_revision', 'plan_version'))):
            raise ReviewContractError()
        seen.add(artifact['id'])
        _text(artifact['title'], 200)
        _text(artifact['content'], 10000)
        if hashlib.sha256(artifact['content'].encode()).hexdigest() != artifact['sha256']:
            raise ReviewContractError()
    return json.loads(_raw(value))


def input_digest(value):
    return hashlib.sha256(b'guduu.ai-review.input.v1\0' + _raw(validate_input(value))).hexdigest()


def validate_result(value, source):
    """Advisory findings must reference this exact delivery; no approval field."""
    source = validate_input(source)
    _keys(value, 'version input_digest summary findings')
    if (type(value['version']) is not int or value['version'] != 1 or
            value['input_digest'] != input_digest(source)):
        raise ReviewContractError()
    _text(value['summary'], 2000)
    findings = value['findings']
    if type(findings) is not list or len(findings) > 24:
        raise ReviewContractError()
    for finding in findings:
        _keys(finding, 'artifact_id step_index severity issue suggestion')
        index = finding['step_index']
        if (type(index) is not int or not 0 <= index < len(source['steps']) or
                finding['artifact_id'] != source['artifacts'][index]['id'] or
                finding['severity'] not in ('info', 'warning', 'error')):
            raise ReviewContractError()
        _text(finding['issue'], 2000)
        _text(finding['suggestion'], 2000)
    return json.loads(_raw(value))
