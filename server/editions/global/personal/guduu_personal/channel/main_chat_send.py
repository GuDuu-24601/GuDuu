# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Consent granted by a fresh send for a bounded text-only main AI request."""
from contextvars import ContextVar
from hashlib import sha256
import json
import re
from guduu_personal.privacy import privacy_http as httpx
from guduu_personal.context import history_compaction
from guduu_personal.privacy import privacy_boundary
from guduu_personal.billing import usage_transport
from platform_endpoint import approved_endpoint
from guduu_personal.execution import execution_trace as _trace

PROMPT = (
    "You are GuDuu, the user's main AI. Reply in the user's language using only this "
    "conversation and general knowledge. For requests involving tools, files, live "
    "information, account settings, personal memories, goals, plans to track, or actions, "
    "return only <guduu:needs-context>. Never claim to have accessed data or taken action."
)
_active = ContextVar('main_chat_send', default=None)


def requires_goal_workflow(text):
    """A request to persist or approve a goal needs the account-scoped planner."""
    from guduu_personal.goals import goal_planning
    if getattr(goal_planning, 'requests_connector_plan', lambda _: False)(text):
        return True
    if getattr(goal_planning, 'restore_request', lambda _: False)(text):
        return True
    return bool(re.search(
        r"^\s*(?:please\s+)?(?:create|save|track|replan|revise|approve|adopt)"
        r"(?:\s+(?:and|create|save|the|this|an?|my|new|read-only|test|remaining|revised|current|as)){0,9}"
        r"\s+(?:goal|execution plan)\b"
        r"|^\s*(?:請|\u8bf7)?(?:幫我|\u5e2e我)?(?:建立|創建|\u521b建|儲存|保存|修訂|修\u8ba2|追蹤|跟[\u8e2a蹤]).{0,12}(?:目標|目\u6807)"
        r"|^\s*(?:この目標を作成|이 목표 만들기)", text, re.I))


def visible_messages(turns, text, *, private_send=False):
    excluded = ('attachments', 'association_receipt', 'connection_task',
                'generated_file', 'file_bundle', 'native_action_receipt', 'email_draft')
    eligible = []
    for turn in turns:
        if any(turn.get(k) for k in excluded) or not all(isinstance(turn.get(k), str) for k in ('text', 'reply')):
            continue
        reply = turn['reply']
        if turn.get('memory_refs'):
            # Only the owner's original words carry forward. The previous answer
            # may reveal private context that was authorized for a different send.
            if not private_send or not turn.get('private_memory_sources'):
                continue
            reply = '[Earlier reply omitted]'
        eligible.append({'text': turn['text'], 'reply': reply})
    limit = 40000 - len(PROMPT.encode())
    history = history_compaction.compact_history(eligible, byte_limit=limit, single_turn_limit=limit)
    return [{'role':'system', 'content':PROMPT}, *history, {'role':'user','content':text}]


def message_digest(messages):
    return sha256(json.dumps(messages,ensure_ascii=False,sort_keys=True,separators=(',',':')).encode()).digest()


def device_approval(owner, task):
    active = _active.get()
    if active and active[3:5] == (owner, task):
        return active[5]
    return None


def matches(url, payload):
    active = _active.get()
    return bool(active and (str(url), payload.get('model'), message_digest(payload.get('messages'))) == active[:3]
                and set(payload) == {'model','messages','max_tokens','stream'}
                and payload['stream'] is False and privacy_boundary.platform_route(url, payload['model']))


def _request_text(messages):
    content = messages[-1].get('content') if messages and isinstance(messages[-1], dict) else None
    if isinstance(content, list):
        content = ' '.join(p.get('text', '') for p in content if isinstance(p, dict) and isinstance(p.get('text'), str))
    if isinstance(content, str) and messages[0].get('content') != PROMPT:
        # A private-context send with files, recipients or memories wraps the owner's words in a
        # JSON envelope; route on the words only. JSON the owner typed has no private_memories field.
        try:
            envelope = json.loads(content)
        except ValueError:
            envelope = None
        if isinstance(envelope, dict) and 'private_memories' in envelope and isinstance(envelope.get('request'), str):
            return envelope['request']
    return content if isinstance(content, str) else ''


@_trace.timed("plain_answer")
def answer(settings, messages, owner, task, approval):
    from guduu_personal.catalog import app_skill
    from guduu_personal.context import personal_context_route
    text = _request_text(messages)
    # App requests need the native report and the guduu-app skill; requests about the owner's
    # earlier conversations, goals or reminders need account-scoped recall. Only the full turn has them.
    if app_skill.route(text) or personal_context_route.needs(text):
        return None
    endpoint = settings['endpoint']
    if (not approved_endpoint(endpoint) or settings.get('_meter') is None or settings.get('_web_search')
            or 'plain_chat' not in settings.get('_optional_dispatch', ())):
        return None
    url = endpoint + '/chat/completions'
    if not privacy_boundary.platform_route(url, settings['model']):
        return None
    token = _active.set((url, settings['model'], message_digest(messages), owner, task, approval))
    try:
        with httpx.Client(timeout=60, trust_env=False, follow_redirects=False) as client:
            response = usage_transport.post(client, settings, messages=messages, max_tokens=2048)
    finally:
        _active.reset(token)
    response.raise_for_status()
    result = response.json()
    choice = result['choices'][0]
    reply = choice['message']['content']
    if not isinstance(reply, str) or not reply.strip() or choice['message'].get('tool_calls'):
        raise ValueError('INVALID_MAIN_CHAT_RESPONSE')
    if '<guduu:needs-context>' in reply:
        return None
    from guduu_personal.catalog.capability_availability import strip_actions
    clean = strip_actions(reply)
    return (clean, result.get('usage', {})) if clean else None


class AnswerReady(Exception):
    """Carry a completed plain reply into the normal turn finalization."""
