# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Server-resolved original answers; client text/identity hints are not evidence."""
import hashlib
import json
import re
from urllib.parse import quote, urlsplit
from urllib.request import Request, build_opener, ProxyHandler
from sqlalchemy import select
from .channel_ai_schema import turns
from .workspace import NoRedirect
from .service import OrgError
from .channel_ai_task_control import configured_request_origin


def directory_reader(origin):
    parsed = urlsplit(origin)
    if parsed.scheme not in {'http', 'https'} or not parsed.netloc or parsed.username or parsed.password or parsed.path not in {'', '/'} or parsed.query or parsed.fragment:
        raise ValueError('Configured site origin required')
    origin = origin.rstrip('/')
    request_origin = configured_request_origin(origin)
    def read(token, room):
        try:
            request = Request(origin + '/personal-ai/api/v1/chat',
                data=json.dumps(dict(action='personal_channel_directory', revision='', room=room)).encode(),
                headers={'Authorization': 'Bearer ' + token, 'Origin': request_origin, 'Content-Type': 'application/json'})
            with build_opener(ProxyHandler({}), NoRedirect()).open(request, timeout=5) as response:
                raw = response.read(65537)
            if len(raw) > 65536:
                raise ValueError()
            value = json.loads(raw)
            if value['channel_connection']['room'] != room or type(value['channel_identities']) is not list:
                raise ValueError()
            return value['channel_identities']
        except Exception:
            raise OrgError('REPLY_SOURCE_UNAVAILABLE', 503) from None
    return read


def resolve(conversation, token, room, channel, kind, event, snapshot):
    if kind not in {'task', 'matrix'} or type(event) is not str or not re.fullmatch(r'\$[^\s/?#\\\x00-\x1f]{1,254}', event):
        raise OrgError('INVALID_REQUEST')
    verifier = conversation.authority.verifier
    def fetch(identity):
        if type(identity) is not str or not re.fullmatch(r'\$[^\s/?#\\\x00-\x1f]{1,254}', identity):
            raise OrgError('REPLY_SOURCE_UNAVAILABLE', 409)
        value = verifier.transport('/rooms/' + quote(channel, safe='') + '/event/' + quote(identity, safe=''), token)
        if (type(value) is not dict or value.get('event_id') != identity or value.get('room_id', channel) != channel
                or value.get('type') != 'm.room.message' or value.get('unsigned', {}).get('redacted_because')
                or type(value.get('content', {}).get('body')) is not str or not value['content']['body'].strip()):
            raise OrgError('REPLY_SOURCE_UNAVAILABLE', 409)
        return value
    original = fetch(event)
    if kind == 'task':
        source = original
        identity = hashlib.sha256(event.encode()).hexdigest()[:32]
        with conversation.engine.connect() as conn:
            row = conn.execute(select(turns).where(*conversation.where(turns, room, channel), turns.c.id == identity)).mappings().first()
            if (not row or row['status'] != 'succeeded' or row['actor'] != snapshot['actor']
                    or not conversation.authority.visible(snapshot, json.loads(row['audience']))):
                raise OrgError('REPLY_AUTHOR_REQUIRED', 403)
            saved = conversation.open(row)
            answer = saved.get('original_result', saved.get('result'))
            if not answer:
                raise OrgError('REPLY_SOURCE_UNAVAILABLE', 409)
    else:
        directory = getattr(conversation, 'reply_directory', None)
        if not directory:
            raise OrgError('REPLY_SOURCE_UNAVAILABLE', 503)
        if not any(row.get('user_id') == original.get('sender') for row in directory(token, channel)):
            raise OrgError('REPLY_SOURCE_UNAVAILABLE', 403)
        content = original['content']
        source = fetch(content.get('m.relates_to', {}).get('m.in_reply_to', {}).get('event_id'))
        answer = dict(reply=content['body'], plan=None)
    if verifier.address(source.get('sender')) != snapshot['actor']:
        raise OrgError('REPLY_AUTHOR_REQUIRED', 403)
    value = dict(question=source['content']['body'], answer=answer)
    if len(json.dumps(value, ensure_ascii=False).encode()) > 18000:
        raise OrgError('TASK_RUN_CONTEXT_LIMIT', 409)
    digest = hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
    return value, digest


def current_matrix(conversation, token, channel, event):
    verifier = conversation.authority.verifier
    base = '/rooms/' + quote(channel, safe='')
    original = verifier.transport(base + '/event/' + quote(event, safe=''), token)
    response = verifier.transport(base + '/relations/' + quote(event, safe='') + '/m.replace/m.room.message?limit=100', token)
    if response.get('next_batch'):
        raise OrgError('REPLY_SOURCE_UNAVAILABLE', 409)
    edits = [e for e in response.get('chunk', []) if e.get('sender') == original.get('sender')
             and not e.get('unsigned', {}).get('redacted_because')
             and e.get('content', {}).get('m.relates_to') == {'rel_type': 'm.replace', 'event_id': event}
             and type(e.get('content', {}).get('m.new_content', {}).get('body')) is str]
    latest = max(edits, key=lambda e: (e.get('origin_server_ts', 0), e.get('event_id', '')), default=None)
    return dict(reply=latest['content']['m.new_content']['body'] if latest else original['content']['body'], plan=None), latest['event_id'] if latest else ''


def publisher(origin):
    # Same trusted configured origin used for the identity directory.
    directory_reader(origin)
    origin = origin.rstrip('/')
    request_origin = configured_request_origin(origin)
    def publish(token, channel, event, identity, text, expected):
        try:
            request = Request(origin + '/personal-ai/api/v1/chat', data=json.dumps(dict(
                action='reply_revision_publish', revision=identity, room=channel, event=event, text=text, expected=expected)).encode(),
                headers={'Authorization': 'Bearer ' + token, 'Origin': request_origin, 'Content-Type': 'application/json'})
            with build_opener(ProxyHandler({}), NoRedirect()).open(request, timeout=25) as response:
                raw = response.read(4097)
            value = json.loads(raw)
            if len(raw) > 4096 or type(value.get('event_id')) is not str or not value['event_id'].startswith('$'):
                raise ValueError()
            return value['event_id']
        except Exception:
            raise OrgError('REPLY_PUBLISH_UNKNOWN', 503) from None
    return publish


def personal_revision_generator(origin, *, action="reply_revision_generate", timeout=55):
    """Forward the requester's bearer, never organization/bot credentials."""
    directory_reader(origin)
    origin = origin.rstrip('/')
    request_origin = configured_request_origin(origin)
    def generate(token, channel, event, kind, identity, prompt, *, cached_only=False):
        try:
            request = Request(origin + '/personal-ai/api/v1/chat', data=json.dumps(dict(
                action=action, revision=identity, room=channel, event=event, kind=kind, prompt=prompt, **({'cached_only': True} if cached_only else {})), ensure_ascii=False, separators=(',', ':')).encode('utf-8'),
                headers={'Authorization': 'Bearer ' + token, 'Origin': request_origin, 'Content-Type': 'application/json'})
            with build_opener(ProxyHandler({}), NoRedirect()).open(request, timeout=timeout) as response:
                raw = response.read(100001)
            value = json.loads(raw)['revision_generation']
            if (len(raw) > 100000 or type(value) is not dict or set(value)-{'task_budget','review_budget','authorization_pending','selection_pending'} != ({'state', 'text', 'model', 'billing', 'usage', 'budget'} if value.get('state')=='budget_paused' and action in ('task_agent_generate','task_conversation_generate') else {'state', 'text', 'model', 'billing', 'usage'})
                    or value['state'] not in (('succeeded','uncertain','budget_paused','review_limited') if action in ('task_agent_generate','task_conversation_generate') else ('succeeded','uncertain')) or value['billing'] not in ('reported', 'unknown', 'not_sent')
                    or type(value['text']) is not str or len(value['text']) > 16000
                    or type(value['model']) is not str or len(value['model']) > 256):
                raise ValueError()
            if 'authorization_pending' in value and (value['authorization_pending'] is not True or value['state'] != 'uncertain' or value['text'] or action not in ('task_agent_generate','task_conversation_generate')):
                raise ValueError('invalid_authorization_pending')
            if 'selection_pending' in value and (value['selection_pending'] is not True or value['state'] != 'uncertain' or value['text'] or value['billing'] != 'reported' or action != 'task_agent_generate'):
                raise ValueError('invalid_selection_pending')
            status=value.get('task_budget')
            if status is not None:
                if (type(status) is not dict or set(status)!={'limit','spent','held','remaining','warning','state'}
                        or any(type(status[k]) not in (int,float) or not 0<=status[k]<=10**12 for k in ('limit','spent','held','remaining'))
                        or type(status['warning']) is not bool or status['state'] not in ('open','paused','complete','cancelled')):raise ValueError('invalid_task_budget')
            review=value.get('review_budget')
            if review is not None and (type(review) is not dict or set(review)!={'initial_budget','limit','spent','held','remaining'} or any(type(v) not in (int,float) or not 0<=v<=10**12 for v in review.values())):raise ValueError('invalid_review_budget')
            if value['state']=='budget_paused':
                validate_agent_budget(value['budget'])
                if value['billing']=='unknown':raise ValueError()
            usage = value['usage']
            if usage is not None:
                if (type(usage) is not dict or set(usage) != {'input_tokens', 'output_tokens', 'cached_input_tokens', 'total_tokens'}
                        or any(type(n) is not int or not 0 <= n <= 10**9 for n in usage.values())
                        or usage['total_tokens'] != usage['input_tokens'] + usage['output_tokens']
                        or usage['cached_input_tokens'] > usage['input_tokens']):
                    raise ValueError()
            if (value['billing'] == 'reported') != (usage is not None):
                raise ValueError()
            return value
        except Exception as exc:
            # Preserve a safe diagnostic category, never upstream text or tokens.
            code = getattr(exc, 'code', None)
            if type(code) is int and 400 <= code <= 599:
                raise OrgError('PERSONAL_REVISION_HTTP_' + str(code), 503) from None
            raise OrgError('PERSONAL_REVISION_UNAVAILABLE', 503) from None
    return generate


def personal_coding_client(origin):
    directory_reader(origin)
    origin=origin.rstrip('/')
    request_origin = configured_request_origin(origin)
    def call(token,room,identity,name,arguments,event=""):
        request=Request(origin+'/personal-ai/api/v1/chat',data=json.dumps(dict(action='coding_tool',revision='',room=room,request=identity,name=name,arguments=arguments,event=event)).encode(),headers={'Authorization':'Bearer '+token,'Origin':request_origin,'Content-Type':'application/json'})
        with build_opener(ProxyHandler({}),NoRedirect()).open(request,timeout=65) as response:raw=response.read(50001)
        if len(raw)>50000:raise ValueError('coding_response_limit')
        value=json.loads(raw)
        if type(value)!=dict:raise ValueError('coding_response_invalid')
        return value
    return call


def validate_agent_budget(value):
    if type(value)!=dict or set(value)!={'generation','quote'} or not isinstance(value['generation'],str) or not re.fullmatch('[a-f0-9]{32}',value['generation']):raise ValueError('invalid_budget')
    q=value['quote']
    if type(q)!=dict or set(q)!={'id','revision','expiresAt','title','minimum','maximum','available','periodLimit','spent','approved','additional'}:raise ValueError('invalid_quote')
    if any(not isinstance(q[k],str) or not re.fullmatch('[a-f0-9]{32}',q[k]) for k in ('id','revision')):raise ValueError('invalid_quote')
    if type(q['title']) is not str or len(q['title'])>200 or type(q['additional']) is not bool:raise ValueError('invalid_quote')
    import math
    if any(type(q[k]) not in (int,float) or not math.isfinite(q[k]) or not 0<=q[k]<=10**16 for k in ('expiresAt','minimum','maximum','available','periodLimit','spent','approved')):raise ValueError('invalid_quote')


def personal_agent_budget(origin):
    directory_reader(origin);origin=origin.rstrip('/')
    request_origin = configured_request_origin(origin)
    def call(token,generation,operation,quote_id=None,quote_revision=None):
        body=dict(action='task_agent_budget',generation=generation,operation=operation)
        if operation=='confirm':body.update(quote_id=quote_id,quote_revision=quote_revision)
        from .budget_confirmation_audit import trace
        headers={'Authorization':'Bearer '+token,'Origin':request_origin,'Content-Type':'application/json'}
        observed=trace()
        if operation=='confirm' and observed:headers['X-GuDuu-Budget-Trace']=observed
        request=Request(origin+'/personal-ai/api/v1/chat',data=json.dumps(body).encode(),headers=headers)
        with build_opener(ProxyHandler({}),NoRedirect()).open(request,timeout=30) as response:raw=response.read(10001)
        value=json.loads(raw)['agent_budget']
        if len(raw)>10000 or set(value)!={'generation','quote','confirmed'} or value['generation']!=generation or type(value['confirmed']) is not bool:raise ValueError('invalid_budget')
        if value['quote'] is not None:validate_agent_budget(dict(generation=generation,quote=value['quote']))
        if value['confirmed'] and value['quote'] is not None:raise ValueError('invalid_budget')
        return value
    return call
