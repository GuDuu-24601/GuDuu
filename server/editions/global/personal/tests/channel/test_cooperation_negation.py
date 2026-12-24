# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Request routing must preserve file delivery when channel creation is forbidden."""
import ast
from pathlib import Path
import unittest
from guduu_personal.channel import cooperation
from guduu_personal.files import generated_files

F3='FLOW-1113-F3 文檔驗收：請直接生成一個可下載的 Markdown 文件，文件名 flow_f3_budget.md，標題“紙橋讀書會預算 F3”。內容為10人讀書會，飲品120元、材料80元，合計200元，人均20元，最後寫“原版標記：F3-青橋”。只生成文檔，不創建頻道任務，不調用終端，不保存記憶，不發送外部消息。'

class CooperationNegationTests(unittest.TestCase):
 def test_actual_initial_app_route_keeps_requested_file_format(self):
  tree=ast.parse((Path(__file__).resolve().parents[2] / 'guduu_personal/chat/admission.py').read_text())
  assignment=next(n for n in ast.walk(tree) if isinstance(n,ast.Assign) and any(isinstance(t,ast.Name) and t.id=='cooperation_mode' for t in n.targets) and 'cooperation.requested' in ast.unparse(n))
  reset=next(n for n in ast.walk(tree) if isinstance(n,ast.If) and isinstance(n.test,ast.Name) and n.test.id=='cooperation_mode' and len(n.body)==1 and isinstance(n.body[0],ast.Assign) and ast.unparse(n.body[0])=='output_format = None')
  ns=dict(cooperation=cooperation,report_kind=None,files=[],retry=None,text=F3,previous_plan=None,current={'turns':[]},output_format=generated_files.requested(F3))
  ns['host'] = __import__('types').SimpleNamespace(cooperation=cooperation)
  exec(compile(ast.Module(body=[assignment,reset],type_ignores=[]),'app.py','exec'),ns)
  self.assertFalse(ns['cooperation_mode']);self.assertEqual(ns['output_format'],'md')
 def test_negated_channel_or_plan_mentions_do_not_route_to_task_planning(self):
  cases=[F3,'生成Markdown文件，不要創建頻道。','請製作 Markdown 檔案，請勿建立任務。','導出CSV。不需要協作計劃。','Generate a Markdown file; do not create a collaboration plan.','Generate a Markdown file. Don’t start a cooperation plan.','不要創建頻道','不創建任務','請不要每天監控新聞']
  for text in cases:
   with self.subTest(text=text):self.assertFalse(cooperation.requested(text,None))
 def test_positive_and_recurring_task_requests_are_retained(self):
  for text in ['創建一個讀書會任務頻道','請你每天監控新聞並生成Markdown報告','幫我定期生成CSV文件','請你，每天監控新聞並生成Markdown報告','請幫我制定協作方案','Create a collaboration plan.','不要生成文件，但是創建讀書會頻道','不創建Bot，但創建一個任務頻道']:
   with self.subTest(text=text):self.assertTrue(cooperation.requested(text,None))
 def test_existing_discussion_and_explicit_draft_adjustment_are_retained(self):
  self.assertTrue(cooperation.requested('每週一即可',None,True))
  self.assertTrue(cooperation.requested('把方案改成每週一',{'state':'draft'}))
  self.assertFalse(cooperation.requested('把方案改成每週一',{'state':'draft','channel_creation':{'room':'existing'}}))
if __name__=='__main__':unittest.main()
