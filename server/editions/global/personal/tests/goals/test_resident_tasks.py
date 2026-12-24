# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Authenticated chat uses the real goal state machine with isolated I/O."""
import unittest
from unittest.mock import patch
import test_sessions as fixture
import test_chat_execution as chat
from guduu_personal.goals import resident_tasks as tasks, goal_operations as operations

app = fixture.service


class Resident(unittest.TestCase):
    call = fixture.Sessions.call
    state = fixture.Sessions.state
    request = chat.ChatExecution.request
    send = chat.ChatExecution.send

    def setUp(self):
        fixture.Sessions.setUp(self)
        with app.database() as c:
            tasks.install(c)
            for table in ('resident_tasks','personal_ideas','personal_goal_grants','personal_goal_runs','personal_goal_outbox'):
                c.execute('DELETE FROM '+table)
        self.enterContext(patch.object(app,'resident_chat_actor','one',create=True))
        self.binding = self.enterContext(patch.object(operations,'binding',return_value='rev1'))
        self.io = self.enterContext(patch.object(operations,'run',return_value=dict(status='ready',partial=False,items=[{'name':'private'}])))
        self.model = self.enterContext(patch.object(tasks,'review',return_value='proof'))

    def plan(self, text='用AI核驗GitHub倉庫數量'):
        turn = self.send(text)
        self.assertEqual(turn['goal_progress']['state'],'proposed')
        self.ident = turn['goal_receipt']
        self.advance()
        self.io.assert_not_called()
        self.model.assert_not_called()

    def advance(self):
        tasks.advance(app,'one',self.ident)

    def approve(self):
        command = self.request('確認執行 #'+self.ident[:8])
        for _ in range(2):
            res = self.call(command)
            self.assertEqual(res.status_code,200,res.json)
        self.advance()

    def test_metered(self):
        self.plan()
        self.approve()
        self.advance()
        self.advance()
        turn = self.send('查看成果')
        self.assertEqual(turn['goal_progress']['state'],'delivered',turn['reply'])
        self.assertNotIn('private',turn['reply'])
        self.assertIn('1 項',turn['reply'])
        self.io.assert_called_once()
        self.model.assert_called_once()
        self.binding.return_value='rev2'
        self.assertNotIn('1 項',self.state()['turns'][-1]['reply'])

    def test_no_charge(self):
        self.plan('統計倉庫數量')
        self.approve()
        self.advance()
        self.assertEqual(self.send('查看進度')['goal_progress']['state'],'delivered')
        self.model.assert_not_called()

    def test_incomplete(self):
        self.plan()
        self.io.return_value['partial']=True
        self.approve()
        self.advance()
        self.assertEqual(self.send('查看進度')['goal_progress']['state'],'failed')
        self.model.assert_not_called()

    def test_unknown(self):
        self.plan()
        self.approve()
        self.model.side_effect=TimeoutError
        with self.assertRaises(TimeoutError):
            self.advance()
        self.advance()
        self.model.assert_called_once()
        self.assertEqual(self.send('查看成果')['goal_progress']['state'],'blocked')

    def test_permission(self):
        self.plan()
        self.binding.return_value='rev2'
        self.assertEqual(self.call(self.request('確認執行')).status_code,409)
        with self.assertRaises(ValueError):
            tasks.advance(app,'two',self.ident)
        self.io.assert_not_called()

    def test_normal(self):
        async def answer(*args,**kwargs):
            return 'hello',{}
        with patch.object(app,'generate',answer):
            self.assertEqual(self.send('你好')['reply'],'hello')
        self.io.assert_not_called()

    def attempt(self):
        with app.database(readonly=True) as c:
            row = c.execute('SELECT * FROM personal_goal_runs WHERE actor=? AND goal=?',('one',self.ident)).fetchone()
            return row['state'],app.unseal('one','goal-run:'+row['id'],row['document'])

    def test_resume_sealed_read_without_second_io(self):
        self.plan()
        with patch.object(tasks.flow,'settle',side_effect=SystemExit):
            with self.assertRaises(SystemExit):
                self.approve()
        state,data = self.attempt()
        self.assertEqual(state,'dispatching')
        self.assertNotIn('private',str(data['pending_read']))
        self.advance()
        self.advance()
        self.io.assert_called_once()
        self.model.assert_called_once()
        self.assertEqual(self.send('查看成果')['goal_progress']['state'],'delivered')

    def test_checkpoint_revocation(self):
        self.plan()
        with patch.object(tasks.flow,'settle',side_effect=SystemExit):
            with self.assertRaises(SystemExit):
                self.approve()
        self.binding.return_value = 'new'
        self.advance()
        self.assertEqual(self.attempt()[1]['reason'],'scope_changed')
        self.advance()
        self.io.assert_called_once()
        self.model.assert_not_called()

    def test_lost_before_checkpoint_explicit_retry(self):
        self.plan()
        with patch.object(tasks,'checkpoint',side_effect=SystemExit):
            with self.assertRaises(SystemExit):
                self.approve()
        with app.database() as c:
            c.execute("UPDATE personal_goal_runs SET updated=updated-100")
        self.advance()
        self.advance()
        self.assertEqual(self.send('查看進度')['goal_progress']['state'],'uncertain')
        self.io.assert_called_once()
        self.model.assert_not_called()
        self.send('重試讀取 #'+self.ident[:8])
        self.advance()
        self.advance()
        self.assertEqual(self.io.call_count,2)
        self.assertEqual(len(self.attempt()[1]['retry_history']),1)
        self.model.assert_called_once()

    def test_read_during_unrelated_write(self):
        import time
        self.plan('統計倉庫數量')
        self.send('確認執行')
        work=tasks.flow.claim(app,'one',self.ident,time.time())
        with app.database():
            result=tasks.dispatch(app,work)
        self.assertEqual(result['count'],1)
        self.assertLess(result['diagnostic']['elapsed_ms'],2000)
        self.io.assert_called_once()

    def test_late_response_never_settles_or_replays(self):
        import threading
        import time
        entered,release=threading.Event(),threading.Event()
        def hang(*args,**kw):
            entered.set()
            release.wait(3)
            return dict(status='ready',partial=False,items=[{'name':'hidden'}])
        self.io.side_effect=hang
        self.plan()
        try:
            with patch.object(tasks.diag,'DEADLINE',0.15):
                self.approve()
            self.assertTrue(entered.is_set())
            self.assertEqual(self.attempt()[0],'uncertain')
            self.assertEqual(self.attempt()[1]['reason'],'deadline')
            self.assertEqual(self.call(self.request('重試讀取')).status_code,409)
        finally:
            release.set()
        for _ in range(100):
            if not tasks.diag._active:break
            time.sleep(.01)
        self.advance()
        self.assertEqual(self.attempt()[0],'uncertain')
        self.assertNotIn('count',self.attempt()[1]['result'])
        self.model.assert_not_called()
        self.io.assert_called_once()

    def test_failure_diagnostic_and_retry_history(self):
        self.plan()
        self.io.side_effect=ValueError('CAPABILITY_CHANGED')
        self.approve()
        state,data=self.attempt()
        self.assertEqual((state,data['reason']),('failed','scope_changed'))
        self.assertEqual(data['result']['diagnostic']['requests'],0)
        self.io.side_effect=None
        self.send('重試讀取')
        self.advance()
        history=self.attempt()[1]['retry_history']
        self.assertEqual(history[0]['result']['reason'],'scope_changed')
        self.assertNotEqual(history[0]['attempt'],self.attempt()[1]['attempt'])

    def assert_retired(self):
        with app.database(readonly=True) as c:
            task = c.execute('SELECT state FROM resident_tasks WHERE actor=? AND goal=?',
                             ('one', self.ident)).fetchone()
            self.assertEqual(task[0], 'blocked')
            self.assertFalse(tasks.flow.grant(app, c, 'one', self.ident)[0]['enabled'])
        self.binding.return_value = 'rev1'
        with patch.object(tasks, 'advance', side_effect=AssertionError) as polled:
            app.pump_read_executor()
            polled.assert_not_called()
        for command in ('重試讀取', '確認執行', '繼續執行'):
            self.assertEqual(self.call(self.request(command+' #'+self.ident[:8])).status_code, 409)
        self.assertEqual(self.send('查看成果')['goal_progress']['state'], 'stopped')
        self.model.assert_not_called()

    def test_revoke_before_claim(self):
        self.plan()
        self.assertEqual(self.call(self.request('確認執行')).status_code,200)
        self.binding.return_value = 'changed'
        self.advance()
        self.assert_retired()
        self.io.assert_not_called()

    def test_revoked_checkpoint_is_atomic(self):
        self.plan()
        with patch.object(tasks.flow, 'settle', side_effect=SystemExit):
            with self.assertRaises(SystemExit):
                self.approve()
        with patch.object(operations,'binding',side_effect=ValueError('CONNECTION_REQUIRED')):
            with patch.object(tasks.flow.goal_followup,'save',side_effect=SystemExit):
                with self.assertRaises(SystemExit):
                    self.advance()
            self.assertEqual(self.attempt()[0], 'dispatching')
            self.advance()
        self.assertNotIn('pending_read', self.attempt()[1])
        self.assert_retired()
        self.io.assert_called_once()

    def test_recover_old_failed_waiting_grant(self):
        self.plan()
        self.io.side_effect = ValueError('CAPABILITY_CHANGED')
        self.approve()
        self.binding.return_value = 'rev2'
        app.pump_read_executor()
        self.assert_retired()
        self.io.assert_called_once()
