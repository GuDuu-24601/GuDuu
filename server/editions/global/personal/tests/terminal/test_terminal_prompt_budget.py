# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Complete terminal prompt limits, without live requests or stored-history edits."""
import copy
import json
import unittest
from unittest.mock import patch
from types import SimpleNamespace
from guduu_personal.terminal import local_coding as m
from test_local_coding import LocalDecisions, Rejected


class PromptBudget(unittest.TestCase):
    def setUp(self):
        self.app = SimpleNamespace(Rejected=Rejected)
        self.context = dict(goal='Current task', updates=['Current request'], plan=['Keep scope'],
                            notes='Prior failure must be reviewed', capabilities={'network':False,'git_write':False},
                            conversation=[{'role':'user','content':'old '*2000},
                                          {'role':'assistant','content':'recent'},
                                          {'role':'user','content':'current'}], receipts=[])

    def test_appended_multibyte_references_count_and_history_is_unchanged(self):
        original=copy.deepcopy(self.context)
        suffix='\nconnection_material: '+json.dumps({'data':'\u4e2d'*19000},ensure_ascii=False)
        value=m.fit_prompt(self.app,self.context,suffix)
        self.assertLessEqual(len(value.encode()),64000)
        reduced=json.loads(value[:-len(suffix)])
        self.assertEqual(reduced['conversation'],original['conversation'][-2:])
        for key in ('goal','updates','plan','notes','capabilities'):
            self.assertEqual(reduced[key],original[key])
        self.assertTrue(value.endswith(suffix))
        self.assertEqual(self.context,original)

    def test_exact_utf8_boundary(self):
        self.context['conversation']=self.context['conversation'][-2:]
        base=json.dumps(self.context,ensure_ascii=False,separators=(',',':'))
        suffix='x'*(64000-len(base.encode()))
        self.assertEqual(len(m.fit_prompt(self.app,self.context,suffix[:-1]).encode()),63999)
        self.assertEqual(len(m.fit_prompt(self.app,self.context,suffix).encode()),64000)
        with self.assertRaises(Rejected) as caught:m.fit_prompt(self.app,self.context,suffix+'x')
        self.assertEqual(caught.exception.code,'TASK_CONTEXT_LIMIT')

    def test_ordinary_gateway_character_boundary(self):
        self.context['conversation']=self.context['conversation'][-2:]
        base=json.dumps(self.context,ensure_ascii=False,separators=(',',':'))
        suffix='x'*(32000-len(base))
        from attachment_protocol import clean_content
        value=m.fit_prompt(self.app,self.context,suffix,max_characters=32000)
        self.assertEqual(len(value),32000)
        self.assertEqual(clean_content(value,images_allowed=True),value)
        with self.assertRaises(Rejected):
            m.fit_prompt(self.app,self.context,suffix+'x',max_characters=32000)

    def test_failure_and_latest_receipts_preserved(self):
        failed={'state':'failed','exit_code':9,'output':'failure'}
        latest={'state':'completed','exit_code':0,'output':'latest upload result'}
        self.context['receipts']=[failed,{'state':'completed','exit_code':0,'output':'x'*20000},latest]
        value=m.fit_prompt(self.app,self.context,'x'*50000)
        reduced=json.loads(value[:-50000])
        self.assertEqual(reduced['receipts'],[failed,latest])

    def test_failed_receipts_cannot_be_removed_to_fit(self):
        self.context['conversation']=self.context['conversation'][-2:]
        self.context['receipts']=[{'state':'failed','exit_code':9,'output':'x'*4000} for _ in range(8)]
        original=copy.deepcopy(self.context)
        with self.assertRaises(Rejected):m.fit_prompt(self.app,self.context,'x'*40000)
        self.assertEqual(self.context,original)


class GenerationBudget(LocalDecisions):
    def test_irreducible_references_do_not_reserve_or_call_model(self):
        original=copy.deepcopy(self.body)
        with patch('guduu_personal.connectors.connection_access.read_material',return_value={'status':'read','repository':'owner/repo','data':'x'*65000}):
            result=m.generate(self.app,'owner',self.body)['local_coding']
        self.assertEqual(result['failure'],'MODEL_CONTEXT_LIMIT')
        self.assertEqual(result['billing'],'not_started')
        self.assertEqual(result['state'],'rejected')
        with patch('guduu_personal.connectors.connection_access.recheck_material'):
            self.assertEqual(m.generate(self.app,'owner',self.body)['local_coding'],result)
        self.post.assert_not_called()
        self.app.model_settings.assert_not_called()
        self.assertEqual(self.body,original)

    def test_actual_sent_payload_includes_references_inside_limit(self):
        self.body['context']['conversation']=[{'role':'user','content':'x'*4000} for _ in range(15)]
        self.body['context']['conversation'][-1]['content']='Current request'
        original=copy.deepcopy(self.body)
        with patch('guduu_personal.connectors.connection_access.read_material',return_value={'status':'read','repository':'owner/repo','data':'y'*16000}), patch('guduu_personal.connectors.connection_access.recheck_material'):
            result=m.generate(self.app,'owner',self.body)['local_coding']
        self.assertEqual(result['state'],'succeeded')
        prompt=self.post.call_args.kwargs['messages'][-1]['content']
        self.assertLessEqual(len(prompt.encode()),64000)
        from attachment_protocol import clean_content
        self.assertEqual(clean_content(prompt,images_allowed=True),prompt)
        self.assertIn('connection_material:',prompt)
        self.assertIn('Current request',prompt)
        self.assertEqual(self.body,original)

    def test_auto_irreducible_content_stops_before_selection(self):
        with patch('guduu_personal.connectors.connection_access.read_material',return_value={'status':'read','repository':'owner/repo','data':'x'*33000}):
            result=m.generate(self.app,'owner',self.body)['local_coding']
        self.assertEqual(result['failure'],'MODEL_CONTEXT_LIMIT')
        self.assertEqual(result['billing'],'not_started')
        self.app.model_settings.assert_not_called()
        self.post.assert_not_called()
