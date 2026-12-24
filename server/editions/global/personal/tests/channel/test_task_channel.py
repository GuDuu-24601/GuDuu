# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Task-channel contract cases; authored only, awaiting delegated execution."""
import json
import unittest
from guduu_personal.channel import cooperation as tasks

class TaskChannelContract(unittest.TestCase):
    def fields(self):
        return dict(goal='盯重要郵件',channel='郵箱助理',participants='同一個主 AI',tasks='檢查重要郵件',resources='郵箱連接待接入',approval='讀取需連接；發送刪除另行授權',limits='每小時；待接入，未啟動',deliverables='重要郵件在頻道提醒')

    def test_monitor_request_and_followup(self):
        self.assertTrue(tasks.requested('我需要你幫我盯一下郵箱',None))
        self.assertFalse(tasks.requested('不要幫我監控郵箱',None))
        self.assertFalse(tasks.requested('這封郵件是什麼意思',None))
        self.assertTrue(tasks.requested('每小時一次',None,True))
        self.assertTrue(tasks.requested('不要監控了',None,True))

    def test_clarification_does_not_create_a_plan(self):
        reply,fields,active=tasks.response(json.dumps({'state':'clarify','message':'哪些郵件算重要？','fields':None}))
        self.assertIsNone(fields);self.assertTrue(active)
        self.assertEqual(reply,'哪些郵件算重要？')

    def test_ready_is_descriptive_not_execution(self):
        _,fields,active=tasks.response(json.dumps({'state':'ready','message':'可以建立郵箱任務頻道。','fields':self.fields()}))
        self.assertFalse(active)
        content=tasks.task_content({'task_id':'a'*32,'fields':fields})
        self.assertEqual(content['state'],'awaiting_setup')
        self.assertNotIn('enabled',content)
        self.assertEqual(tasks.room_task([{'type':tasks.TASK_EVENT,'state_key':'','content':content}]),content)

    def test_invalid_or_overlong_names_rejected(self):
        for value in ['x'*81,'a\nb']:
            fields=self.fields();fields['channel']=value
            with self.assertRaises(ValueError):tasks.response(json.dumps({'state':'ready','message':'ready','fields':fields}))
        with self.assertRaises(ValueError):tasks.response(json.dumps({'state':'clarify','message':'question','fields':self.fields()}))

    def test_cannot_claim_running_via_room_state(self):
        content=tasks.task_content({'task_id':'a'*32,'fields':self.fields()});content['state']='running'
        with self.assertRaises(ValueError):tasks.room_task([{'type':tasks.TASK_EVENT,'state_key':'','content':content}])

    def test_discussion_closes_and_null_legacy_plan_is_safe(self):
        self.assertFalse(tasks.discussion([{'status':'succeeded','cooperation':None}]))
        self.assertFalse(tasks.discussion([{'status':'succeeded','task_discussion':True},{'status':'succeeded','task_discussion_closed':True}]))

if __name__=='__main__':unittest.main()
