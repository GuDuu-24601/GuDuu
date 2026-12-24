# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Offline deterministic replay of original model/tool interactions.

Only installed trusted orchestration code is run. All model/tool dependencies
come from the tape; archive content is never Python, a URL to fetch, or a command.
"""
import asyncio
import hashlib
import json
from pathlib import Path

MAX_INPUT=48*1024*1024


class ReplayMismatch(ValueError):pass


class RecordedFailure(Exception):
    def __init__(self, original_type):
        self.original_type=original_type
        super().__init__("RECORDED_FAILURE")


def canonical(value):
    return json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(',',':'),allow_nan=False)


def verify(bundle):
    if type(bundle) is not dict or bundle.get('version')!=1 or bundle.get('authorization_to_execute') is not False:
        raise ReplayMismatch('INVALID_TAPE')
    document=dict(bundle);digest=document.pop('sha256',None)
    if hashlib.sha256(canonical(document).encode()).hexdigest()!=digest:raise ReplayMismatch('TAPE_DIGEST_MISMATCH')
    if bundle.get('state')!='captured':raise ReplayMismatch('INCOMPLETE_TAPE')
    events=bundle.get('events')
    if type(events) is not list or not events or len(events)>256:raise ReplayMismatch('INVALID_EVENTS')
    if events[0].get('kind')!='request' or events[-1].get('kind')!='delivery':raise ReplayMismatch('INCOMPLETE_TAPE')
    return events


async def replay_loop(start,events):
    from guduu_personal.execution import agent_loop
    source=start['value']
    import harness_bridge
    backend=source.get('backend',{'name':'native'})
    if backend!=harness_bridge.identity():raise ReplayMismatch('EXECUTION_BACKEND_MISMATCH')
    if hashlib.sha256(Path(agent_loop.__file__).read_bytes()).hexdigest()!=source['source_sha256']:
        raise ReplayMismatch('ORCHESTRATOR_VERSION_MISMATCH')
    if 'protocol_sha256' in source:
        from guduu_personal.execution import tool_protocol
        if hashlib.sha256(Path(tool_protocol.__file__).read_bytes()).hexdigest()!=source['protocol_sha256']:
            raise ReplayMismatch('TOOL_PROTOCOL_VERSION_MISMATCH')
    group=start['operation']
    children=[event for event in events if event.get('parent')==group]
    endings=[event for event in events if event.get('operation')==group and event['value'].get('phase') in ('result','error')]
    if len(endings)!=1:raise ReplayMismatch('INCOMPLETE_LOOP')
    index=0

    def take(kind,expected=None):
        nonlocal index
        # Harness polling frequency is not a request input. False cancellation
        # observations may differ with IPC scheduling; true/error boundaries may not.
        if backend['name']=='nanomuse' and kind!='loop_cancel':
            while index<len(children) and children[index]['kind']=='loop_cancel' and children[index]['value']=={'result':False}:index+=1
        if index>=len(children):raise ReplayMismatch('MISSING_EVENT')
        event=children[index];index+=1
        if event['kind']!=kind:raise ReplayMismatch('EVENT_ORDER_MISMATCH')
        for key,value in (expected or {}).items():
            if canonical(event['value'].get(key))!=canonical(value):raise ReplayMismatch('ORIGINAL_REQUEST_MISMATCH')
        return event

    def outcome(kind,operation):
        event=take(kind)
        if event['operation']!=operation:raise ReplayMismatch('OPERATION_MISMATCH')
        value=event['value']
        if value['phase']=='error':
            # Only known exception classes, never import a class named by input.
            classes={'ValueError':ValueError,'TimeoutError':TimeoutError,'RuntimeError':RuntimeError,
                     'CancelledError':asyncio.CancelledError}
            error=classes.get(value['type'])
            if error is None:raise RecordedFailure(value['type'])
            raise error(value.get('message') or 'RECORDED_FAILURE')
        if value['phase']!='result':raise ReplayMismatch('MISSING_RESULT')
        return value

    async def step(messages):
        event=take('loop_model',{'phase':'start','messages':messages})
        result=outcome('loop_model',event['operation'])
        return result['reply'],result['usage']

    def tool(spec):
        async def invoke(arguments):
            event=take('loop_tool',{'phase':'start','tool':spec['name'],'arguments':arguments})
            return json.loads(outcome('loop_tool',event['operation'])['result_json'])
        return agent_loop.Tool(spec['name'],spec['description'],spec['parameters'],invoke)

    def callback(kind,expected=None):
        value=take(kind,expected)['value']
        if 'error' in value:raise RecordedFailure(value['error'])
        return value['result']
    def cancelled():
        if backend['name']=='nanomuse' and (index>=len(children) or children[index]['kind']!='loop_cancel'):return False
        return callback('loop_cancel')
    def validate(reply):return callback('loop_validation',{'reply':reply})
    ending=endings[0]['value']
    try:
        result=await agent_loop.run(step,source['system'],source['history'],source['text'],
            [tool(spec) for spec in source['tools']],source['max_steps'],
            cancelled if source['has_cancel'] else None,validate if source['has_validator'] else None,
            (lambda:callback('loop_clock')) if source.get('has_clock') else None)
    except ReplayMismatch:raise
    except BaseException as exc:
        if ending['phase']!='error' or ending['type']!=getattr(exc,'original_type',type(exc).__name__):raise ReplayMismatch('ERROR_OUTCOME_MISMATCH') from None
        result=None
    else:
        if ending['phase']!='result' or canonical(result)!=canonical(ending['result']):raise ReplayMismatch('FINAL_RESULT_MISMATCH')
    if backend['name']=='nanomuse':
        while index<len(children) and children[index]['kind']=='loop_cancel' and children[index]['value']=={'result':False}:index+=1
    if index!=len(children):raise ReplayMismatch('UNCONSUMED_EVENTS')
    return {'operation':group,'outcome':ending['phase'],'exact_model_inputs':True,'exact_tool_inputs':True,'observed_results_match':True}


def replay(bundle):
    events=verify(bundle)
    loops=[event for event in events if event['kind']=='agent_loop' and event['value'].get('phase')=='start']
    results=[asyncio.run(replay_loop(start,events)) for start in loops]
    # HTTP bodies are retained exactly (SDK) or as original JSON payloads (the
    # synchronous adapter). Validate readability without connecting to endpoints.
    import base64
    for event in events:
        if event['kind'] in ('http_request','http_response') and 'body_base64' in event['value']:
            base64.b64decode(event['value']['body_base64'],validate=True)
    return {'state':'replayed','original_content':True,'loops':results,
            'model_requests':sum(e['kind']=='http_request' for e in events),
            'captured_source_status':bundle.get('source_status'),
            'provider_calls':0,'original_tool_handlers_called':0,'writes':0,
            'semantic_model_regeneration':False}


def main():
    import sys,socket,subprocess
    def deny(*args,**kwargs):raise ReplayMismatch('EXTERNAL_EFFECT_FORBIDDEN')
    socket.socket.connect=deny;socket.socket.connect_ex=deny;socket.create_connection=deny
    subprocess.Popen=deny
    raw=sys.stdin.buffer.read(MAX_INPUT+1)
    if len(raw)>MAX_INPUT:raise SystemExit('TAPE_TOO_LARGE')
    try:result=replay(json.loads(raw))
    except (ValueError,TypeError,KeyError,RecursionError):raise SystemExit('REPLAY_REJECTED')
    print(json.dumps(result,sort_keys=True))


if __name__=='__main__':main()
