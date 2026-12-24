# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""P0-02a: private avatar profile metadata, not an execution or permission policy.

Profiles reuse the authenticated account's identity, rules and skill catalogue.
No supplied source is fetched, no skill is enabled and no text enters model context.
"""
import copy
import json
import re
import time
import uuid

from guduu_personal.catalog import skills

SCHEMA_VERSION = 1
FIELDS = {'role', 'purpose', 'sources', 'deliverables', 'boundaries', 'missing_data', 'skill_ids'}
LIMITS = {'role': 80, 'purpose': 2000, 'missing_data': 1000}
LIST_LIMITS = {'sources': (12, 300), 'deliverables': (12, 300), 'boundaries': (12, 300), 'skill_ids': (30, 100)}
RESEARCH_EXAMPLE = {
    'role': '研究員',
    'purpose': '圍繞用戶明確的問題和範圍整理資料、比較方案，區分事實、推斷與尚未確認的信息。',
    'sources': ['用戶明確指定且獲准讀取的資料', '實際可訪問的官方文檔與公開來源'],
    'deliverables': ['問題與研究範圍', '帶來源的結論和比較', '來源分歧及未確認項'],
    'boundaries': ['讀取範圍由實際權限決定', '不自行購買資料、聯繫他人或發佈成果'],
    'missing_data': '說明缺少的資料和對結論的影響，不編造來源、引用或已完成的操作。',
    'skill_ids': [],
}


class InvalidProfile(ValueError):
    pass


def text(value, limit):
    if type(value) is not str or len(value) > limit:
        raise InvalidProfile('INVALID_PROFILE_TEXT')
    # Retain ordinary multiline text; reject controls, surrogates and bidi overrides.
    if any((ord(c) < 32 and c not in '\n\t') or 127 <= ord(c) <= 159 or
           0xD800 <= ord(c) <= 0xDFFF or 0x202A <= ord(c) <= 0x202E or
           0x2066 <= ord(c) <= 0x2069 for c in value):
        raise InvalidProfile('INVALID_PROFILE_TEXT')
    return value.strip()


def validate(value):
    if type(value) is not dict or set(value) != FIELDS:
        raise InvalidProfile('INVALID_PROFILE_FIELDS')
    result = {key: text(value[key], limit) for key, limit in LIMITS.items()}
    for key, (count, limit) in LIST_LIMITS.items():
        values = value[key]
        if type(values) is not list or len(values) > count:
            raise InvalidProfile('INVALID_PROFILE_LIST')
        clean = [text(v, limit) for v in values]
        if any(not v for v in clean) or len(set(clean)) != len(clean):
            raise InvalidProfile('INVALID_PROFILE_LIST')
        result[key] = clean
    if any(not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,99}', v) for v in result['skill_ids']):
        raise InvalidProfile('INVALID_SKILL_REFERENCE')
    if len(json.dumps(result, ensure_ascii=False).encode('utf-8')) > 16000:
        raise InvalidProfile('PROFILE_TOO_LARGE')
    return result


def blank():
    return {'role': '', 'purpose': '', 'sources': [], 'deliverables': [],
            'boundaries': [], 'missing_data': '', 'skill_ids': []}


def catalogue():
    # A descriptive example, not an installed research skill or a new Bot.
    return [{'id': 'guduu-research-profile', 'version': 1, 'source': 'guduu',
             'kind': 'profile_example', 'profile': copy.deepcopy(RESEARCH_EXAMPLE)}]


def projection(account):
    saved = account.get('avatar_profile')
    if saved is None:
        profile, version, updated = blank(), 0, None
    else:
        if saved.get('schema_version') != SCHEMA_VERSION:
            raise InvalidProfile('UNSUPPORTED_PROFILE_VERSION')
        profile = validate(saved['profile'])
        version, updated = saved['version'], saved['updated']
    available = {s['id']: s for s in skills.catalog(account)}
    references = []
    for identifier in profile['skill_ids']:
        skill = available.get(identifier)
        references.append({'id': identifier, 'exists': skill is not None,
                           'enabled': bool(skill and skill['enabled']),
                           'missing': list(skill['missing']) if skill else ['skill_removed']})
    return {
        'bot': 'personal-main', 'schema_version': SCHEMA_VERSION,
        'version': version, 'updated': updated, 'profile': profile,
        'identity': {'name': account.get('name', 'GuDuu'), 'avatar': account.get('avatar_png', '')},
        'inherited': {'rules': 'existing_personal_rules', 'skills': references},
        'source': 'personal', 'runtime_applied': False, 'grants_permissions': False,
    }


def update(account, value, expected_version):
    if type(expected_version) is not int or expected_version < 0:
        raise InvalidProfile('INVALID_PROFILE_VERSION')
    current = projection(account)
    if expected_version != current['version']:
        raise InvalidProfile('PROFILE_CHANGED')
    clean = validate(value)
    known = {s['id'] for s in skills.catalog(account)}
    if any(identifier not in known for identifier in clean['skill_ids']):
        raise InvalidProfile('UNKNOWN_SKILL_REFERENCE')
    if clean == current['profile']:
        return False
    account['avatar_profile'] = {'schema_version': SCHEMA_VERSION,
                                'version': current['version'] + 1,
                                'updated': time.time(), 'profile': clean}
    account['revision'] = uuid.uuid4().hex
    return True


def handle(app, actor, body):
    action = body.get('action')
    required = {'action', 'revision'}
    if action == 'avatar_profile_save':
        required |= {'profile', 'profile_version'}
    elif action != 'avatar_profile_read':
        raise app.Rejected('INVALID_REQUEST')
    if set(body) != required or type(body.get('revision')) is not str:
        raise app.Rejected('INVALID_REQUEST')
    # actor comes only from the normal authenticated chat route, never the body.
    if app.identify() != actor:
        raise app.Rejected('LOGIN_REQUIRED', 401)
    with app.database() as connection:
        account = app.account(connection, actor)
        if action == 'avatar_profile_save':
            if body['revision'] != account['revision']:
                raise app.Rejected('CHANGED', 409)
            # Existing pending turns compare account revision; do not invalidate
            # an unrelated in-flight generation just to save descriptive metadata.
            if connection.execute("SELECT 1 FROM turns WHERE actor=? AND status='pending'", (actor,)).fetchone():
                raise app.Rejected('PROFILE_BUSY', 409)
            try:
                changed = update(account, body['profile'], body['profile_version'])
            except InvalidProfile as error:
                raise app.Rejected(str(error), 409 if str(error) == 'PROFILE_CHANGED' else 400) from None
            if changed:
                app.save(connection, actor, account)
        result = app.snapshot(connection, actor)
        result['profile_templates'] = catalogue()
    return result
