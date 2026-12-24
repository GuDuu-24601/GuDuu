# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Offline streaming and final-result gates."""
import json
import unittest
from flask import Flask, jsonify
from terminal_stream import ModelStream, events, visible_reply, stream_response

class StreamingTests(unittest.TestCase):
 def test_openai_partial_then_usage(self):
  output=[];s=ModelStream(False,output.append)
  s.feed(json.dumps({'id':'r','choices':[{'delta':{'content':'hello'},'finish_reason':None}]}))
  self.assertEqual(output,['hello'])
  with self.assertRaises(ValueError):s.result()
  s.feed(json.dumps({'choices':[{'delta':{'content':' world'},'finish_reason':'stop'}]}))
  s.feed(json.dumps({'choices':[],'usage':{'prompt_tokens':2,'completion_tokens':3,'total_tokens':5}}));s.feed('[DONE]')
  self.assertEqual(s.result()['choices'][0]['message']['content'],'hello world');self.assertEqual(s.result()['usage']['total_tokens'],5)
 def test_claude_excludes_thinking_and_retains_cache(self):
  output=[];s=ModelStream(True,output.append)
  for v in [{'type':'message_start','message':{'id':'r','role':'assistant','usage':{'input_tokens':2,'output_tokens':0,'cache_read_input_tokens':3}}},{'type':'content_block_delta','delta':{'type':'thinking_delta','thinking':'private'}},{'type':'content_block_delta','delta':{'type':'text_delta','text':'answer'}},{'type':'message_delta','delta':{'stop_reason':'end_turn'},'usage':{'output_tokens':4}},{'type':'message_stop'}]:s.feed(json.dumps(v))
  self.assertEqual(output,['answer']);self.assertEqual(s.result()['usage']['cache_read_input_tokens'],3)
 def test_reject_truncated_missing_usage_tools_and_overflow(self):
  for v in ({'choices':[{'delta':{'tool_calls':[{}]}}]},{'choices':[{'delta':{'content':'x'*16001}}]}):
   with self.assertRaises(ValueError):ModelStream(False,lambda _:None).feed(json.dumps(v))
  s=ModelStream(False,lambda _:None);s.feed(json.dumps({'choices':[{'delta':{'content':'x'},'finish_reason':'stop'}]}));s.feed('[DONE]')
  with self.assertRaises(ValueError):s.result()
  with self.assertRaises(ValueError):list(events(['data: {}']))
  with self.assertRaises(ValueError):list(events(['data: '+('x'*100),''],limit=30))
 def test_only_reply_previewed_with_split_escapes(self):
  raw='```json\n{"notes":"hidden","reply":"Hello\\nworld \\ud83d\\ude00","command":"rm -rf"}';last=''
  for end in range(len(raw)+1):
   text=visible_reply(raw[:end]);self.assertTrue(text.startswith(last));last=text
  self.assertEqual(last,'Hello\nworld \U0001f600')
 def test_flask_final_and_error(self):
  app=Flask(__name__)
  @app.route('/ok')
  def ok():
   def work(emit):emit('one');return jsonify(done=True)
   return stream_response(work)
  @app.route('/bad')
  def bad():
   def work(emit):raise ValueError('private exception')
   return stream_response(work)
  with app.test_client() as client:
   items=[json.loads(v) for v in events(client.get('/ok').data.decode().splitlines())]
   self.assertEqual([v['event'] for v in items],['delta','result']);self.assertEqual(items[-1]['value']['body'],{'done':True})
   failure=client.get('/bad').data.decode();self.assertIn('503',failure);self.assertNotIn('private exception',failure)

class MeteringStreamTests(unittest.TestCase):
 def test_final_receipt_settles_once_and_disconnect_does_not_retry(self):
  import httpx
  from unittest.mock import Mock
  from guduu_personal.billing.usage_transport import MeteredCall
  usage={'prompt_tokens':2,'completion_tokens':3,'total_tokens':5}
  frames=[{'event':'delta','value':'answer'},{'event':'result','value':{'status':200,'body':{'usage':usage}}}]
  payload={'messages':[{'role':'user','content':'task'}],'max_tokens':10,'stream':True}
  for complete in (True,False):
   calls=[];journal=Mock();meter=MeteredCall(journal,'personal','owner',task='task',purpose='dialogue',model='model')
   meter.dispatch_authorization=Mock(return_value='scoped-fixture-key')
   def handler(request):
    self.assertEqual(request.headers['Authorization'],'Bearer scoped-fixture-key')
    calls.append(request);return httpx.Response(200,headers={'Content-Type':'text/event-stream'},text=''.join('data: '+json.dumps(v)+'\n\n' for v in (frames if complete else frames[:1])))
   with httpx.Client(transport=httpx.MockTransport(handler)) as client:
    if complete:self.assertEqual(meter.post(client,'https://gateway.invalid',headers={},payload=payload,on_delta=lambda _:None).json()['usage'],usage)
    else:
     with self.assertRaises(ValueError):meter.post(client,'https://gateway.invalid',headers={},payload=payload,on_delta=lambda _:None)
   meter.dispatch_authorization.assert_called_once_with(meter)
   self.assertEqual(len(calls),1);journal.reserve_tokens.assert_called_once();journal.settle.assert_called_once()
   self.assertEqual(journal.settle.call_args.args[-1],usage if complete else None)

class EmptyReceiptTests(unittest.TestCase):
 def test_empty_complete_stream_retains_usage_for_gateway_rejection(self):
  s=ModelStream(False,lambda _:None)
  s.feed(json.dumps({'choices':[{'delta':{},'finish_reason':'length'}],'usage':{'prompt_tokens':2,'completion_tokens':8,'total_tokens':10}}));s.feed('[DONE]')
  self.assertEqual(s.result()['usage']['total_tokens'],10)
  self.assertEqual(s.result()['choices'][0]['message']['content'],'')

class DispatchAuthorizationTests(unittest.TestCase):
 def test_revoked_authorization_never_dispatches_in_either_mode(self):
  from unittest.mock import Mock
  from guduu_personal.billing.usage_transport import MeteredCall
  for stream in (False,True):
   journal=Mock();client=Mock();meter=MeteredCall(journal,'personal','owner',task='task',purpose='dialogue',model='model')
   meter.dispatch_authorization=Mock(side_effect=ValueError('AUTHORIZATION_REVOKED'))
   with self.assertRaisesRegex(ValueError,'AUTHORIZATION_REVOKED'):
    meter.post(client,'https://gateway.invalid',headers={},payload={'messages':[],'max_tokens':10},on_delta=(lambda _:None) if stream else None)
   client.post.assert_not_called();client.stream.assert_not_called()
   self.assertFalse(meter.dispatched);journal.settle.assert_called_once()
   self.assertTrue(journal.settle.call_args.kwargs['not_dispatched'])
 def test_cancellation_after_authorization_prevents_dispatch_and_replay(self):
  from unittest.mock import Mock
  from guduu_personal.billing.usage_transport import MeteredCall
  for stream in (False,True):
   journal=Mock();client=Mock();guard=Mock(side_effect=[None,ValueError('CANCELLED')])
   meter=MeteredCall(journal,'personal','owner',task='task',purpose='dialogue',model='model',before_dispatch=guard)
   meter.dispatch_authorization=Mock(return_value='fixture')
   with self.assertRaisesRegex(ValueError,'CANCELLED'):
    meter.post(client,'https://gateway.invalid',headers={},payload={'messages':[],'max_tokens':10},on_delta=(lambda _:None) if stream else None)
   with self.assertRaises(Exception):meter.dispatch_key()
   with self.assertRaises(Exception):meter.dispatch()
   client.post.assert_not_called();client.stream.assert_not_called();journal.settle.assert_called_once()
