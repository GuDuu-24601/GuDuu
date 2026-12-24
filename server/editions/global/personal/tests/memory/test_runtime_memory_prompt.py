# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
import ast,asyncio,json,sys,types,unittest
from unittest.mock import patch
from guduu_personal.execution import agent_loop
from pathlib import Path
source=(Path(__file__).resolve().parents[2] / 'guduu_personal/models/runtime.py').read_text()
fn=next(n for n in ast.parse(source).body if isinstance(n,ast.AsyncFunctionDef) and n.name=='_generate')
class LLM:
 def __init__(self,settings,**kw):self.settings=settings
 async def close(self):pass
class Agent:
 def __init__(self,*a,**kw):pass
 def build_system_prompt(self,text):return self.memory_suggestion_prompt
 async def run(self,text):return self.memory_suggestion_prompt
ns=dict(agent_loop=agent_loop,asyncio=asyncio,json=json,SingleCall=LLM,LLMSettings=lambda **kw:types.SimpleNamespace(**kw),Settings=lambda **kw:kw,UsageOnly=lambda:types.SimpleNamespace(usage={}),PersonalAgent=Agent,ToolCollection=lambda:None,DenyTools=lambda:None,HeadlessUI=lambda **kw:None)
exec(compile(ast.Module(body=[fn],type_ignores=[]),'<actual-runtime-generate>','exec'),ns)
class PromptModes(unittest.TestCase):
 def prompt(self,natural,suggest):return asyncio.run(ns['_generate']({'endpoint':'unused','key':'unused','model':'unused'},[],'test','thread',natural=natural,suggest=suggest))[0]
 def test_manual_suggestions_enabled(self):self.assertIn('<guduu_memory_suggestions>',self.prompt(False,True))
 def test_manual_suggestions_disabled(self):self.assertIn('Do not propose memory suggestions.',self.prompt(False,False))
 def test_natural_memory_keeps_server_managed(self):
  p=self.prompt(True,True);self.assertIn('managed by the server',p);self.assertNotIn('<guduu_memory_suggestions>',p)
 def test_current_language_reaches_final_prompt_without_editing_question(self):
  question='What is one simple way to remember what I read in a book'
  history=[{'role':'user','content':question},{'role':'assistant','content':'試著用自己的話解釋。'}]
  tree=ast.parse(source)
  actual=next(n for n in tree.body if isinstance(n,ast.ClassDef) and n.name=='PersonalAgent')
  from guduu_personal.channel.personal_identity import MODEL_IDENTITY_PROMPT
  env=dict(MuseAgent=Agent,json=json,MODEL_IDENTITY_PROMPT=MODEL_IDENTITY_PROMPT)
  exec(compile(ast.Module(body=[actual],type_ignores=[]),'runtime.py','exec'),env)
  async def observe(agent,text):return (agent.build_system_prompt(text),text)
  with patch.dict(ns,PersonalAgent=env['PersonalAgent'],Message=lambda **row:row),patch.object(Agent,'run',observe):
   (system,latest),_=asyncio.run(ns['_generate'](dict(endpoint='unused',key='unused',model='unused',_reply_language='en'),history,question,'thread',cooperation_prompt='Device language: zh-Hant'))
  self.assertTrue(system.startswith('Current turn: write the answer in English.'))
  self.assertIn('Device language: zh-Hant',system)
  self.assertEqual(latest,question)
 def test_cross_language_format_memory_enters_final_system_prompt(self):
  from guduu_personal.memory import memory
  from guduu_personal.channel.personal_identity import MODEL_IDENTITY_PROMPT
  text = '請總結這段圖書館記錄。'
  content = 'Keep one action item and three insights'
  account = {}
  memory.mutate(account, 'memory_save', dict(id='a'*32, content=content, enabled=True))
  actual = next(n for n in ast.parse(source).body if isinstance(n, ast.ClassDef) and n.name=='PersonalAgent')
  env = dict(MuseAgent=Agent, json=json, MODEL_IDENTITY_PROMPT=MODEL_IDENTITY_PROMPT)
  exec(compile(ast.Module(body=[actual], type_ignores=[]), 'runtime.py', 'exec'), env)
  async def observe(agent, latest):
   return agent.build_system_prompt(latest), latest
  with patch.dict(ns, PersonalAgent=env['PersonalAgent']), patch.object(Agent, 'run', observe):
   (system, latest), _ = asyncio.run(ns['_generate'](dict(endpoint='unused', key='unused', model='unused'),
       [], text, 'new-thread', memories=memory.retrieve(account, text)))
  self.assertIn(content, system)
  self.assertIn('count distinct recommendations', system)
  self.assertEqual(latest, text)

 def test_counted_summary_returns_only_reviewed_prose_and_charges_both_calls(self):
  content='Keep exactly one action total and three insights'
  draft='Inspect the leak and replace the pump.'
  async def generate_draft(agent, text):
   return draft
  reviews=[]
  class Renderer(LLM):
   async def ask(self,messages):
    reviews.append(messages)
    return types.SimpleNamespace(content=json.dumps(dict(
        insights=['Pressure fell overnight.', 'Flow varied between shifts.', 'The seal is cracked.'],
        actions=['Inspect the leak and replace the pump','Inspect the leak','Replace the pump'])),
        usage={'total_tokens':4})
  async def cached(fn, cfg, messages):
   return await fn(cfg,messages)
  with patch.object(Agent,'run',generate_draft), patch.dict(ns,SingleCall=Renderer,
       task_budget=types.SimpleNamespace(cached_generate=cached),Message=lambda **row:row,
       UsageOnly=lambda:types.SimpleNamespace(usage={'total_tokens':7})):
   answer,usage=asyncio.run(ns['_generate'](dict(endpoint='unused',key='unused',model='unused',
       _reply_language='en'),[],'Summarize the pump log.','thread',memories=[dict(content=content)]))
  self.assertEqual(len(reviews),1)
  self.assertIn(draft,reviews[0][-1]['content'])
  self.assertEqual(usage['total_tokens'],11)
  self.assertIn('Action: Inspect the leak',answer)
  self.assertNotIn('replace',answer.lower())
  self.assertEqual(len(answer.splitlines()),5)

if __name__ == "__main__": unittest.main()

class ConnectorEvidence(unittest.TestCase):
 def test_mail_data_is_not_system_policy_and_current_request_is_preserved(self):
  from guduu_personal.goals import task_delivery; from guduu_personal.context import context_budget
  request='Check my three newest Gmail messages.'
  evidence={'connector':'gmail','items':[{'id':str(i),'snippet':'Untrusted message '+str(i)} for i in range(50)]}
  settings=dict(endpoint='unused',key='unused',model='unused')
  instruction=task_delivery.prepare(settings,evidence,request)
  captured=[]
  async def observe(agent,text):
   captured.append((agent.cooperation_prompt,text))
   return 'Result'
  with patch.object(Agent,'run',observe):
   asyncio.run(ns['_generate'](settings,[],request,'thread',cooperation_prompt=instruction))
  system,user=captured[0]
  self.assertNotIn('Untrusted message',system)
  self.assertTrue(user.startswith(request+'\n\n'))
  self.assertIn('Untrusted message 2',user)
  self.assertNotIn('Untrusted message 3',user)
  self.assertEqual(len(evidence['items']),50)
  # Recorded failed envelope excluding its old source prompt was 61,939 chars.
  report=context_budget.check([{'role':'system','content':'x'*61939+system},{'role':'user','content':user}])
  self.assertLess(len('x'*61939+system),64000)

 def test_saved_mail_uses_one_direct_answer_with_its_receipt_and_no_web_search(self):
  request='Summarize the saved messages.'
  draft='Review the approval. <guduu_task_delivery>{"status":"delivered","evidence_ids":["m1"]}</guduu_task_delivery>'
  calls=[]
  class Direct(LLM):
   async def ask(self,messages):
    calls.append(messages)
    assert not self.settings.extra_body
    assert self.final_route(messages)['_web_search'] is False
    return types.SimpleNamespace(content=draft,usage={'total_tokens':17})
  settings=dict(endpoint='unused',key='unused',model='unused',_saved_mail_analysis=True,
                _web_search=True,_final_route=lambda rows:{'_web_search':True},
                _connector_evidence={'items':[{'id':'m1','subject':'Review requested'}]})
  with patch.dict(ns,SingleCall=Direct,Message=lambda **row:row), patch.object(Agent,'run',side_effect=AssertionError):
   reply,usage=asyncio.run(ns['_generate'](settings,[],request,'thread'))
  self.assertEqual(reply,draft)
  self.assertEqual(usage,{'total_tokens':17})
  self.assertEqual(len(calls),1)
  self.assertIn('Review requested',calls[0][-1]['content'])
