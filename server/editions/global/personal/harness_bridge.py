# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Opt-in isolated nanoMuse backend using host-owned model/tool capabilities.

No provider key or OAuth credential is sent to the subprocess. Default execution
remains native. A caller must supply the verified, network-denied command from the
experiment launcher; neither user text nor model output may select a command.
"""
import asyncio
from contextvars import ContextVar
import json
import hashlib
from pathlib import Path
from guduu_personal.privacy import privacy_mode
import os
import signal
import uuid
from guduu_personal.execution import execution_trace
from guduu_personal.execution import tool_protocol

command_scope=ContextVar('isolated_harness_command',default=None)


def identity():
    command=command_scope.get()
    if not command:return {'name':'native'}
    return {'name':'nanomuse','bridge_sha256':hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),'artifact_sha256':command['identity']}


async def run(step,system,history,text,tools=(),max_steps=4,cancelled=None,validate_final=None):
    from guduu_personal.execution import agent_loop
    command=command_scope.get()
    if not command:raise ValueError('HARNESS_NOT_CONFIGURED')
    registry=tool_protocol.registry(tools);pairs=agent_loop.conversation(history)
    trail=[];usages=[];trace=[];calls=0;pending=None;events=0
    env={'PATH':'/usr/bin:/bin','HOME':command['home'],'TMPDIR':command['home'],'DSH_HOME':command['home'],'NODE_NO_WARNINGS':'1'}
    if privacy_mode.setting('GUDUU_REQUIRE_LOCAL_PRIVACY')!='0':raise RuntimeError('LOCAL_PRIVACY_PATH_UNSUPPORTED')
    process=await asyncio.create_subprocess_exec(*command['argv'],env=env,cwd=command['home'],stdin=asyncio.subprocess.PIPE,stdout=asyncio.subprocess.PIPE,stderr=asyncio.subprocess.DEVNULL,limit=1500000,start_new_session=True)
    async def send(value):
        process.stdin.write((json.dumps(value,ensure_ascii=False)+'\n').encode());await process.stdin.drain()
    async def guarded(awaitable):
        task=asyncio.ensure_future(awaitable)
        try:
            while not task.done():
                if cancelled and cancelled():raise RuntimeError('STOPPED')
                await asyncio.wait({task},timeout=.1)
            if cancelled and cancelled():raise RuntimeError('STOPPED')
            return task.result()
        finally:
            if not task.done():task.cancel()
            if task.cancelled() or not task.done():
                try:await task
                except BaseException:pass
    try:
        await send({'kind':'start','session':uuid.uuid4().hex,'text':text,'tools':[{'name':v.name,'description':v.description,'parameters':v.parameters} for v in registry.values()]})
        while True:
            raw=await asyncio.wait_for(guarded(process.stdout.readline()),timeout=300)
            if not raw:raise RuntimeError('HARNESS_INTERRUPTED')
            message=json.loads(raw);kind=message.get('kind')
            if kind=='event':
                events+=1
                if events>400:raise RuntimeError('HARNESS_EVENT_LIMIT')
                execution_trace.emit('harness_event',reference=str(message.get('type',''))[:64]);continue
            if kind=='model':
                if pending is not None or len(usages)>max_steps:raise RuntimeError('HARNESS_CALL_LIMIT')
                reply,usage=await guarded(step(agent_loop.assemble(system,pairs,text,trail)));usages.append(usage)
                action=agent_loop.parse_action(reply) if registry else None
                if action is not None:
                    if calls>=max_steps:raise RuntimeError('INVALID_REPLY')
                    calls+=1;pending=(reply,action[0])
                elif validate_final and validate_final(reply):raise RuntimeError('INVALID_REPLY')
                await send({'id':message['id'],'result':{'text':reply,'action':action}})
            elif kind=='tool':
                name=message.get('name');tool=registry.get(name)
                if pending is None or name!=pending[1] or tool is None:raise RuntimeError('HARNESS_TOOL_SCOPE')
                try:
                    arguments=tool.validate(message.get('arguments'));execution_trace.emit('tool_started',reference=name)
                    result=await guarded(tool_protocol.invoke(tool,arguments))
                except ValueError as exc:result={'error':str(exc)}
                await send({'id':message['id'],'result':result})
            elif kind=='tool_result':
                if pending is None:raise RuntimeError('HARNESS_RESULT_WITHOUT_CALL')
                rendered='\n'.join(v.get('text','') for v in message.get('content',[]) if v.get('type')=='text')
                try:result=json.loads(rendered)
                except ValueError:result={'error':rendered[:2000],'executed':False}
                status='error' if message.get('error') or type(result) is dict and 'error' in result else 'ok'
                name=pending[1] if pending[1] in registry else 'unknown'
                trace.append({'tool':name,'status':status});execution_trace.emit('tool_finished' if status=='ok' else 'tool_failed',reference=name,reason=None if status=='ok' else 'TOOL_REFUSED')
                trail.extend([{'role':'assistant','content':pending[0].strip()[:agent_loop.MAX_CONTENT]},{'role':'user','content':agent_loop.result_message(name,result,calls>=max_steps)}]);pending=None
            elif kind=='complete':
                if pending is not None or not usages:raise RuntimeError('HARNESS_INCOMPLETE')
                reply=message.get('text')
                if type(reply) is not str:raise RuntimeError('HARNESS_INVALID_RESULT')
                return agent_loop.strip_markers(reply) if registry else reply,usages,trace
            else:raise RuntimeError('HARNESS_FAILED')
    finally:
        if process.returncode is None:
            try:os.killpg(process.pid,signal.SIGTERM)
            except ProcessLookupError:pass
            try:await asyncio.wait_for(process.wait(),timeout=3)
            except asyncio.TimeoutError:
                try:os.killpg(process.pid,signal.SIGKILL)
                except ProcessLookupError:pass
                await process.wait()
