# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
from guduu_personal.execution import execution_replay
"""Provisional text only; final validation remains authoritative.

Previews are encrypted with the pending turn, replaced per model step, and never
become history, a receipt or an action. Snapshot reads repeat local source checks.
"""
import os
import json
import re
import time

from guduu_personal.search import authorized_read_tools
from guduu_personal.context import context_delivery
from guduu_personal.billing import task_budget


def enabled():
    # Enable only after this node/provider passes actual streaming acceptance.
    return os.environ.get("PERSONAL_DIALOGUE_STREAMING")=="1"


def visible(raw):
    # Next-prompt metadata precedes prose. Wait for the complete block, then remove
    # it. All other markup/code suffixes wait for final validation (also hides native
    # action JSON and split opening delimiters without guessing their contents).
    value=raw.lstrip()
    marker='<guduu_next_prompt>'
    if marker.startswith(value):return ''
    if value.startswith(marker):
        end=value.find('</guduu_next_prompt>')
        if end<0:return ''
        value=value[end+len('</guduu_next_prompt>'):].lstrip()
    end=min([value.find(c) for c in ('<','`') if c in value] or [len(value)])
    return value[:end]


def projection(app,c,actor,account,doc,status):
    if status!='pending' or not doc.get('partial_reply'):return ''
    scope=doc.get('stream_scope',{})
    if task_budget.account_fingerprint(account)!=scope.get('account'):return ''
    results=doc.get('authorized_read_results',{})
    # Remote channel permission cannot be proven inside a local snapshot read.
    # Such replies wait for the final live authorization check instead of previewing.
    if any(v.get('rooms') or v.get('remote_permissions') for v in results.values()):return ''
    if not authorized_read_tools.fresh(app,c,actor,account,results):return ''
    safe,_=context_delivery.check(app,c,actor,account,scope.get('associations',[]),scope.get('goals',[]),
                                  scope.get('natural',False),ideas=scope.get('ideas',[]))
    return doc['partial_reply'] if safe else ''


class Preview:
    def __init__(self,app,actor,identity,scope):
        self.app,self.actor,self.identity,self.scope=app,actor,identity,scope
        self.raw='';self.last=0

    def reset(self):
        self.raw='';self.last=0;self.write('')

    def feed(self,delta):
        if type(delta) is not str:raise ValueError('STREAM_DELTA')
        self.raw+=delta
        if len(self.raw)>128000:raise ValueError('STREAM_TOO_LARGE')
        now=time.monotonic()
        if now-self.last<0.3:return
        self.last=now;self.write(visible(self.raw))

    def write(self,text):
        with self.app.database() as c:
            row=c.execute('SELECT status,document FROM turns WHERE actor=? AND id=?',(self.actor,self.identity)).fetchone()
            if not row or row['status']!='pending':raise RuntimeError('STOPPED')
            doc=self.app.unseal(self.actor,self.identity,row['document'])
            doc.update(partial_reply=text,stream_scope=self.scope)
            account=self.app.account(c,self.actor)
            doc['partial_reply']=projection(self.app,c,self.actor,account,doc,row['status'])
            c.execute('UPDATE turns SET document=? WHERE actor=? AND id=?',
                      (self.app.seal(self.actor,self.identity,doc),self.actor,self.identity))


async def _receive(client,url,headers,payload,emit,timeout, _capture=None):
    """The existing gateway's delta/result SSE envelope; exactly one HTTP POST."""
    from guduu_personal.privacy import privacy_http as httpx
    async with client.stream('POST',url,headers=headers,json={**payload,'stream':True},timeout=timeout) as response:
        if response.status_code!=200 or response.headers.get('content-type','').split(';')[0]!='text/event-stream':
            await response.aread();return response
        data=[];size=0
        async for line in response.aiter_lines():
            size+=len(line.encode())+1
            if size>1000000:raise ValueError('STREAM_TOO_LARGE')
            if line.startswith('data:'):data.append(line[5:].lstrip(' '))
            elif not line and data:
                event=json.loads('\n'.join(data));data=[]
                if _capture is not None:_capture.append(event)
                if event.get('event')=='delta':emit(event['value'])
                elif event.get('event')=='result':
                    value=event['value']
                    if type(value.get('status')) is not int or type(value.get('body')) is not dict:raise ValueError('STREAM_RESULT')
                    return httpx.Response(value['status'],json=value['body'],request=response.request)
                else:raise ValueError('STREAM_EVENT')
    raise ValueError('STREAM_INCOMPLETE')


async def receive(client,url,headers,payload,emit,timeout):
    capture=execution_replay.StreamCapture();complete=False
    try:
        result=await _receive(client,url,headers,payload,emit,timeout,_capture=capture)
        complete=True;return result
    finally:capture.finish(complete)
