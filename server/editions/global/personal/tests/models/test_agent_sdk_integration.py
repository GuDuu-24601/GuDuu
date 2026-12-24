# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Actual native SDK orchestration with offline HTTP; no live provider requests."""
import asyncio
import importlib.util
import json
import unittest
from pathlib import Path
from unittest.mock import Mock, patch
import httpx
from guduu_personal.billing import task_budget

spec=importlib.util.spec_from_file_location('agent_sdk_runtime',(Path(__file__).resolve().parents[2] / 'guduu_personal/models/runtime.py'))
runtime=importlib.util.module_from_spec(spec);spec.loader.exec_module(runtime)
from openai import AsyncOpenAI

class AgentSDK(unittest.IsolatedAsyncioTestCase):
    async def exercise(self,pause=False):
        bodies=[];meters=[];clients=[];paused=[False];cache={}
        action='<guduu_action>{"tool":"goal_details","arguments":{"id":"g"}}</guduu_action>'
        async def handle(request):
            body=json.loads(request.content);bodies.append(body)
            self.assertEqual(body['max_tokens'],32000)
            self.assertEqual(request.extensions['timeout']['read'],310)
            self.assertEqual(body['messages'][0]['role'],'system')
            for index,row in enumerate(body['messages'][1:],1):self.assertEqual(row['role'],'user' if index%2 else 'assistant')
            return httpx.Response(200,json={'choices':[{'index':0,'finish_reason':'stop','message':{'role':'assistant','content':action if len(bodies)==1 else 'The next step is review.'}}], 'usage':{'prompt_tokens':3,'completion_tokens':2,'total_tokens':5}})
        original=runtime.SingleCall
        class Offline(original):
            def __init__(self,*args,**kwargs):
                super().__init__(*args,**kwargs);self.unused=self.client
                self.client=AsyncOpenAI(api_key='fixture',base_url='https://fixture.invalid/v1',timeout=self.settings.timeout,max_retries=0,http_client=httpx.AsyncClient(transport=httpx.MockTransport(handle)))
                clients.append(self)
            async def close(self):
                await super().close();await self.unused.close()
        def final_route(messages):
            meter=Mock();meters.append(meter)
            meter.dispatch_key.return_value=None
            def reserve(rows,limit):
                if pause and len(bodies)==1 and not paused[0]:
                    paused[0]=True;raise task_budget.BudgetPause({'fixture':True})
                return limit
            meter.reserve.side_effect=reserve
            return dict(model='fixture',key='fixture',_meter=meter,_output_limit=32000,_response_timeout=300)
        def checkpoint(key,value=None,write=False):
            if write:cache[key]=value
            return cache.get(key)
        settings=dict(endpoint='https://fixture.invalid/v1',key='fixture',model='fixture',_meter=object(),_final_route=final_route)
        data=dict(observed_at=1,goals=[dict(id='g',title='Goal',steps=[dict(title='review')])])
        with patch.object(runtime,'SingleCall',Offline),patch.object(task_budget,'checkpoint',side_effect=checkpoint):
            if pause:
                with self.assertRaises(task_budget.BudgetPause):await runtime.generate(settings,[],'What next?','t',tool_data=data)
                self.assertEqual(len(bodies),1)
            result=await runtime.generate(settings,[],'What next?','t',tool_data=data)
        self.assertEqual(len(bodies),2)
        self.assertEqual(result[0],'The next step is review.')
        self.assertEqual(result[1]['total_tokens'],10)
        self.assertIn('review',bodies[1]['messages'][-1]['content'])
        for meter in meters:
            self.assertLessEqual(meter.dispatch.call_count,1)
        self.assertEqual(sum(m.dispatch.call_count for m in meters),2)
    async def test_real_sdk_tool_loop_preserves_tiers_and_single_dispatch(self):await self.exercise()
    async def test_real_sdk_budget_resume_does_not_repeat_completed_step(self):await self.exercise(pause=True)

    async def test_real_adapter_stream_preserves_meter_and_has_no_retry(self):
        bodies=[];deltas=[]
        async def handle(request):
            body=json.loads(request.content);bodies.append(body)
            self.assertTrue(body['stream']);self.assertEqual(body['max_tokens'],8192)
            final={'choices':[{'finish_reason':'stop','message':{'role':'assistant','content':'Hello'}}],
                   'usage':{'prompt_tokens':3,'completion_tokens':2,'total_tokens':5}}
            events=[{'event':'delta','value':'Hel'},{'event':'delta','value':'lo'},
                    {'event':'result','value':{'status':200,'body':final}}]
            return httpx.Response(200,headers={'content-type':'text/event-stream'},text=''.join('data: '+json.dumps(v)+'\n\n' for v in events))
        meter=Mock();meter.reserve.return_value=8192;meter.dispatch_key.return_value=None
        llm=runtime.SingleCall(runtime.LLMSettings(provider='openai',base_url='https://fixture.invalid/v1',api_key='fixture',model='fixture',max_tokens=8192,max_retries=0,stream=False,vision='off'),meter=meter)
        await llm.client.close()
        llm.client=AsyncOpenAI(api_key='fixture',base_url='https://fixture.invalid/v1',max_retries=0,http_client=httpx.AsyncClient(transport=httpx.MockTransport(handle)))
        llm.preview=Mock();llm.preview.feed.side_effect=deltas.append
        try:
            result=await llm.ask([runtime.Message(role='user',content='Hello')])
            self.assertEqual(result.content,'Hello');self.assertEqual(result.usage['total_tokens'],5)
            self.assertEqual(deltas,['Hel','lo']);self.assertEqual(len(bodies),1)
            meter.dispatch.assert_called_once();meter.reserve.assert_called_once()
            meter.finish.assert_any_call({'prompt_tokens':3,'completion_tokens':2,'total_tokens':5})
            with self.assertRaisesRegex(RuntimeError,'CALL_LIMIT'):await llm.ask([runtime.Message(role='user',content='Hello')])
            self.assertEqual(len(bodies),1)
        finally:await llm.close()

    async def test_retained_image_routes_vision_and_budget_resume_preserves_step_keys(self):
        from guduu_personal.execution.agent_loop import Tool
        bodies=[];meters=[];active=[];cache={};paused=[False]
        async def handle(request):
            body=json.loads(request.content);bodies.append(body)
            if len(bodies)==1:content='<guduu_action>{"tool":"file_read","arguments":{"id":"f"}}</guduu_action>'
            else:
                self.assertEqual(body['model'],'vision')
                self.assertEqual(body['messages'][-1]['content'][1]['image_url']['url'],'data:image/jpeg;base64,fixture')
                content='The chart is blue.'
            return httpx.Response(200,json={'choices':[{'index':0,'finish_reason':'stop','message':{'role':'assistant','content':content}}],
                                          'usage':{'prompt_tokens':3,'completion_tokens':2,'total_tokens':5}})
        original=runtime.SingleCall
        class Offline(original):
            def __init__(self,*args,**kwargs):
                super().__init__(*args,**kwargs);self.unused=self.client
                self.client=AsyncOpenAI(api_key='fixture',base_url='https://fixture.invalid/v1',max_retries=0,http_client=httpx.AsyncClient(transport=httpx.MockTransport(handle)))
            async def close(self):await super().close();await self.unused.close()
        def cfg(media=None):
            meter=Mock();meters.append(meter);meter.dispatch_key.return_value=None
            def reserve(rows,limit):
                if media and not paused[0]:paused[0]=True;raise task_budget.BudgetPause({'fixture':True})
                if media:self.assertGreater(len(json.dumps(rows)),12000)
                return limit
            meter.reserve.side_effect=reserve
            return dict(endpoint='https://fixture.invalid/v1',key='fixture',model='vision' if media else 'text',_meter=meter)
        def read(args):active.append({'id':'f','kind':'image','digest':'d','image':'data:image/jpeg;base64,fixture'});return {'media_attached':True}
        settings=cfg();settings.update(_step_settings=cfg,_media_settings=cfg,_tool_media=lambda:active,
                                       _read_tools=[Tool('file_read','Read fixture',{'id':{'description':'ID','required':True}},read)])
        def checkpoint(key,value=None,write=False):
            if write:cache[key]=value
            return cache.get(key)
        with patch.object(runtime,'SingleCall',Offline),patch.object(task_budget,'checkpoint',side_effect=checkpoint):
            with self.assertRaises(task_budget.BudgetPause):await runtime.generate(settings,[],'Read f','thread',tool_data={'observed_at':1})
            active.clear()
            result=await runtime.generate(settings,[],'Read f','thread',tool_data={'observed_at':1})
        self.assertEqual(result[0],'The chart is blue.');self.assertEqual(len(bodies),2)
        self.assertEqual(sum(m.dispatch.call_count for m in meters),2)

    async def test_planner_uses_actual_image_wire_and_separate_admission(self):
        import sys; from guduu_personal.execution import planning_transport
        bodies=[];meter=Mock();meter.reserve.return_value=8192;meter.dispatch_key.return_value=None
        async def handle(request):
            body=json.loads(request.content);bodies.append(body)
            self.assertEqual(body['messages'][-1]['content'][1]['image_url']['url'],'data:image/jpeg;base64,fixture')
            return httpx.Response(200,json={'choices':[{'index':0,'finish_reason':'stop','message':{'role':'assistant','content':'{"goal":null}'}}],
                                          'usage':{'prompt_tokens':3,'completion_tokens':2,'total_tokens':5}})
        original=runtime.SingleCall
        class Offline(original):
            def __init__(self,*args,**kwargs):
                super().__init__(*args,**kwargs);self.unused=self.client
                self.client=AsyncOpenAI(api_key='fixture',base_url='https://fixture.invalid/v1',max_retries=0,http_client=httpx.AsyncClient(transport=httpx.MockTransport(handle)))
            async def close(self):await super().close();await self.unused.close()
        with patch.dict(sys.modules,{'guduu_personal.models.runtime':runtime}),patch.object(runtime,'SingleCall',Offline):
            result=await asyncio.to_thread(planning_transport.post,None,
                dict(endpoint='https://fixture.invalid/v1',key='fixture',model='vision',_meter=meter),
                messages=[{'role':'system','content':'Plan'},{'role':'user','content':'User request'}],max_tokens=8192,
                files=[{'id':'f','digest':'d','kind':'image','image':'data:image/jpeg;base64,fixture'}])
        self.assertEqual(result.status_code,200);self.assertEqual(len(bodies),1);meter.dispatch.assert_called_once()
        self.assertGreater(len(json.dumps(meter.reserve.call_args.args[0])),12000)
