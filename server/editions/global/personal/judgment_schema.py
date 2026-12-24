# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Pure bounded conversation classification contract; no model or storage access."""
TASK_TYPES = frozenset(('general', 'coding', 'writing', 'reasoning', 'vision', 'video', 'long_context'))
INTENTS = frozenset(('reply', 'task_channel', 'task_execution', 'skill', 'github_connection'))
DIFFICULTIES = frozenset(('standard', 'complex', 'expert'))

REPLY_LANGUAGES = {'en': 'English', 'zh': 'Chinese', 'ja': 'Japanese', 'ko': 'Korean'}

_GOAL_ADVICE = ('goal', 'idea', 'idea_stage', 'goal_execution')
_goal_validator = None


def register_goal_validator(check):
    """Install the node's goal/idea payload validator (see judgment_goals).

    The shared protocol wheel must not import node modules, so goal payloads are
    validated through this hook. Without it, any non-null goal advice is invalid.
    """
    global _goal_validator
    if not callable(check):
        raise TypeError('goal validator must be callable')
    _goal_validator = check


def _goal_advice_valid(value):
    if _goal_validator is None:
        return all(value.get(key) is None for key in _GOAL_ADVICE)
    return _goal_validator(value) is True


def valid(value):
    import re
    return (type(value) is dict and {'intent', 'task_type', 'difficulty'} <= set(value) <= {'intent', 'task_type', 'difficulty', 'web_search', 'public_sources_only', 'connection', 'goal', 'idea', 'idea_stage', 'goal_execution','goal_result','accept_connector_draft','history_queries','needs_planning','read_services','email_compose','unavailable_capabilities','reply_language'}
            and ('reply_language' not in value or type(value['reply_language']) is str and value['reply_language'] in REPLY_LANGUAGES)
            and (type(value.get('unavailable_capabilities',[])) is list and len(value.get('unavailable_capabilities',[]))<=3 and all(type(v) is str and 0<len(v)<=100 for v in value.get('unavailable_capabilities',[])))
            and (type(value.get('read_services',[])) is list and len(value.get('read_services',[]))<=8 and all(type(v) is str and v in ('gmail','youtube','x','notion','dropbox','slack','calendar','drive') for v in value.get('read_services',[])))
            and ('email_compose' not in value or type(value['email_compose']) is bool)
            and ('accept_connector_draft' not in value or type(value['accept_connector_draft']) is bool)
            and ('needs_planning' not in value or type(value['needs_planning']) is bool)
            and (type(value.get('history_queries',[])) is list and len(value.get('history_queries',[]))<=3 and all(type(q) is str and 0<len(q)<=200 for q in value.get('history_queries',[])))
            and (value.get('goal_result') is None or type(value.get('goal_result')) is str and re.fullmatch('[a-f0-9]{32}',value['goal_result']) is not None) and _goal_advice_valid(value)
            and ('connection' not in value or type(value['connection']) is str and value['connection'] in ('none','gmail','gmail_connect','google_status','x','x_status'))
            and ('public_sources_only' not in value or type(value['public_sources_only']) is bool)
            and ('web_search' not in value or type(value['web_search']) is bool)
            and type(value['intent']) is str and value['intent'] in INTENTS
            and type(value['task_type']) is str and value['task_type'] in TASK_TYPES
            and type(value['difficulty']) is str and value['difficulty'] in DIFFICULTIES)


CORE = frozenset(('intent', 'task_type', 'difficulty'))
OPTIONAL = frozenset(('web_search', 'public_sources_only', 'connection', 'goal', 'idea', 'idea_stage', 'goal_execution', 'goal_result', 'history_queries', 'needs_planning', 'read_services', 'email_compose', 'unavailable_capabilities', 'reply_language','accept_connector_draft'))
GOAL_FIELDS = frozenset(('goal', 'idea', 'idea_stage', 'goal_execution', 'goal_result'))


def normalize(value):
    """Keep valid routing when optional advice is bad; never repair action payloads."""
    if type(value) is not dict or not CORE <= value.keys() or value.keys() - CORE - OPTIONAL:
        return None
    base = {key: value[key] for key in CORE}
    if not valid(base):
        return None
    result = dict(base)
    invalid = set()
    for key in OPTIONAL & value.keys():
        try:
            accepted = valid({**base, key: value[key]})
        except (TypeError, ValueError, KeyError):
            accepted = False
        if accepted:
            result[key] = value[key]
        else:
            invalid.add(key)
    # Goal creation/binding/result advice is one dependency group. A malformed
    # member must not turn a rejected update into an unrelated new operation.
    if invalid & GOAL_FIELDS:
        for key in GOAL_FIELDS:
            result.pop(key, None)
    if result.get('idea_stage'):
        for key in GOAL_FIELDS - {'idea_stage'}:
            result.pop(key, None)
    return result


def truncated_route(raw):
    """Read only complete leading routing fields from a length-limited JSON object.

    Never complete JSON, recover goals, or retry a model request. The prompt puts
    these fields first so lengthy plans cannot erase an already-complete route.
    """
    import json
    decoder = json.JSONDecoder()
    raw = raw.lstrip()
    if not raw.startswith('{'):
        return None
    offset = 1
    result = {}
    allowed = CORE | {'web_search', 'public_sources_only', 'connection', 'needs_planning'}
    while offset < len(raw):
        try:
            offset += len(raw[offset:]) - len(raw[offset:].lstrip())
            key, offset = decoder.raw_decode(raw, offset)
            if key in result:
                return None
            if key not in allowed:
                break
            offset += len(raw[offset:]) - len(raw[offset:].lstrip())
            if raw[offset:offset+1] != ':':
                break
            offset += 1
            offset += len(raw[offset:]) - len(raw[offset:].lstrip())
            value, end = decoder.raw_decode(raw, offset)
            end += len(raw[end:]) - len(raw[end:].lstrip())
            if raw[end:end+1] not in (',', '}'):
                break
            result[key] = value
            if raw[end:end+1] == '}':
                break
            offset = end + 1
        except (ValueError, TypeError):
            break
    return normalize(result)
