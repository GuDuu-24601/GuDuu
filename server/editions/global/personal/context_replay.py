# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Content-free, bounded request-envelope reproductions. Never dispatch a model.

Only character classes, roles and content shape survive capture. A reproduction
can verify admission boundaries, not semantic behavior or original request bytes.
"""
import json
from collections import Counter

ROLES = ('system', 'user', 'assistant', 'tool', 'developer')
SAMPLES = ('a', 'é', '中', '😀', '\n', '\x00')
MAX_ROWS = 256
MAX_CHARS = 1000000
STAGES = ('assembly', 'planning', 'sdk', 'transport')


def capture(messages, *, terminal=False, stage='transport'):
    if stage not in STAGES or len(messages) > MAX_ROWS:
        return None
    rows, total = [], 0
    for row in messages:
        if row.get('role') not in ROLES:
            return None
        content = row.get('content')
        if isinstance(content, str):
            text, kind = content, 'string'
        elif isinstance(content, list):
            text = ''.join(p.get('text', '') for p in content
                           if isinstance(p, dict) and p.get('type') == 'text')
            kind = 'parts'
        else:
            return None
        total += len(text)
        if total > MAX_CHARS:
            return None
        counts = [0] * len(SAMPLES)
        for char, count in Counter(text).items():
            if char in '\\"\b\f\n\r\t':
                index = 4
            elif ord(char) < 32:
                index = 5
            else:
                index = len(char.encode('utf-8')) - 1
            counts[index] += count
        rows.append({'role': row['role'], 'kind': kind, 'counts': counts})
    from guduu_personal.context import context_budget
    return {'version': 1, 'stage': stage, 'terminal': terminal, 'rows': rows,
            'limits': context_budget.report([])['limits']}


def validate(value):
    if type(value) is not dict or set(value) != {'version', 'stage', 'terminal', 'rows', 'limits'}:
        raise ValueError('INVALID_REPLAY_SHAPE')
    if type(value['version']) is not int or value['version'] != 1 or value['stage'] not in STAGES or type(value['terminal']) is not bool:
        raise ValueError('INVALID_REPLAY_SHAPE')
    limits = value['limits']
    if type(limits) is not dict or set(limits) != {'system', 'message', 'total', 'messages', 'text_json_bytes'} or any(type(n) is not int or n <= 0 for n in limits.values()):
        raise ValueError('INVALID_REPLAY_SHAPE')
    rows = value['rows']
    if type(rows) is not list or len(rows) > MAX_ROWS:
        raise ValueError('INVALID_REPLAY_SHAPE')
    total = 0
    for row in rows:
        if type(row) is not dict or set(row) != {'role', 'kind', 'counts'} or row['role'] not in ROLES or row['kind'] not in ('string', 'parts'):
            raise ValueError('INVALID_REPLAY_SHAPE')
        counts = row['counts']
        if type(counts) is not list or len(counts) != len(SAMPLES) or any(type(n) is not int or n < 0 for n in counts):
            raise ValueError('INVALID_REPLAY_SHAPE')
        total += sum(counts)
        if total > MAX_CHARS:
            raise ValueError('REPLAY_SIZE_LIMIT')
    return value


def reconstruct(value):
    validate(value)
    rows = []
    for row in value['rows']:
        text = ''.join(sample * n for sample, n in zip(SAMPLES, row['counts']))
        rows.append({'role': row['role'], 'content': text if row['kind'] == 'string'
                     else [{'type': 'text', 'text': text}]})
    return rows


def replay(value):
    from guduu_personal.context import context_budget
    rows = reconstruct(value)
    try:
        report = context_budget.check(rows, decision_format='fixture' if value['terminal'] else None)
        outcome = 'accepted'
    except context_budget.ContextLimit as exc:
        report, outcome = exc.report, exc.code
    return {'kind': 'synthetic_context_envelope', 'outcome': outcome, 'report': report,
            'stage': value['stage'], 'original_content_reconstructed': False,
            'policy_matches': value['limits'] == report['limits'],
            'provider_calls': 0, 'tool_calls': 0}


if __name__ == '__main__':
    import sys
    # Read a single exported event's replay_shape, never accounts or databases.
    raw = sys.stdin.buffer.read(131073)
    if len(raw) > 131072:
        raise SystemExit('REPLAY_INPUT_LIMIT')
    try:
        result = replay(json.loads(raw))
    except (ValueError, TypeError, KeyError):
        raise SystemExit('INVALID_REPLAY_SHAPE')
    print(json.dumps(result, ensure_ascii=False, sort_keys=True))
