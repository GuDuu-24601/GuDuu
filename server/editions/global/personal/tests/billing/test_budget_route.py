# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Exercise the production chat dispatcher with Flask and isolated dependencies."""
import ast
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch
import os, sys, unittest
from flask import Flask, request, jsonify
from guduu_personal.context import revision_budget
from guduu_personal.execution import chat_dispatch

class RouteTests(unittest.TestCase):
 def setUp(self):
  class Rejected(Exception):
   def __init__(self,code,status=400):self.code,self.status=code,status
  self.app=Flask(__name__)
  self.app.register_error_handler(Rejected,lambda e:(jsonify(error=e.code),e.status))
  scope=dict(__name__=__name__,identify=lambda:'owner',os=os,sys=sys,request=request,jsonify=jsonify,Rejected=Rejected,
   ROOM_MEMORY_SUPPORTED=False,chat_dispatch=chat_dispatch,github_connection=SimpleNamespace(renew=Mock()),ROOT=Path('/unused'))
  from guduu_personal.chat.routes import bind_chat, create_blueprint
  host = SimpleNamespace(**scope)
  self.app.register_blueprint(create_blueprint(bind_chat(host)))
  self.client=self.app.test_client()
  self.body=dict(action='task_agent_budget',generation='a'*32,operation='confirm',quote_id='b'*32,quote_revision='c'*32)
 def test_exact_budget_envelope_reaches_strict_handler(self):
  with patch.object(revision_budget,'handle',return_value={'agent_budget':{'confirmed':True}}) as handler:
   result=self.client.post('/personal-ai/api/v1/chat',json=self.body)
   self.assertEqual(result.status_code,200)
   self.assertEqual(handler.call_args.args[1:],('owner',self.body))
 def test_other_operations_still_require_account_revision(self):
  result=self.client.post('/personal-ai/api/v1/chat',json={'action':'settings'})
  self.assertEqual((result.status_code,result.json['error']),(400,'INVALID_REQUEST'))
 def test_extra_revision_is_rejected_by_budget_handler(self):
  # Keep the real handler's exact-field check, before it can access any database.
  fake=SimpleNamespace(Rejected=type('Rejected',(Exception,),{}))
  with self.assertRaises(fake.Rejected):
   revision_budget.handle(fake,'owner',dict(self.body,revision='unrelated'))
