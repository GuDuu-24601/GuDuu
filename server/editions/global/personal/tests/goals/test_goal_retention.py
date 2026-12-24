# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Bounded goal follow-up retention; isolated fixtures, no billing or live data."""
import hashlib
import json
import unittest
import uuid
import test_idea_board as fixture
from guduu_personal.goals import goal_followup
from guduu_personal.goals import goal_automation
from guduu_personal.goals import goal_execution
from guduu_personal.goals import goal_retention as retention
from guduu_personal.goals import idea_board

DAY = 86400
NOW = 1_800_000_000.0


class GoalRetention(unittest.TestCase):
    tearDown = fixture.IdeaBoard.tearDown

    def setUp(self):
        fixture.IdeaBoard.setUp(self)
        goal_followup.install(self.c);goal_automation.install(self.c);goal_execution.install(self.c);retention.install(self.c);self.c.commit()

    def goal(self, status='active', followup=True):
        ident = str(uuid.uuid4())
        value = {'id':ident,'text':'t','created':1,'stage':'converted',
                 'goal':{'id':str(uuid.uuid4()),'title':'G','status':status,'followup_enabled':followup}}
        self.c.execute('INSERT INTO personal_ideas VALUES(?,?,?,?)',('owner',ident,'r',self.app.seal('owner',idea_board.KIND+ident,value)))
        return ident

    def count(self, table, where='1', args=()):
        return self.c.execute(f'SELECT count(*) FROM {table} WHERE {where}', args).fetchone()[0]

    def purge(self):
        return retention.purge(self.app, NOW)

    def test_review_history_pruned_but_latest_recent_and_young_orphans_kept(self):
        active, gone = self.goal(), str(uuid.uuid4())
        for goal, day, age in [(active,'old',120),(active,'older',121),(active,'recent',10),
                               (gone,'orphan-old',40),(gone,'orphan-young',10)]:
            self.c.execute('INSERT INTO personal_goal_reviews VALUES(?,?,?,?,?)',('owner',goal,day,NOW-age*DAY,'{}'))
        only = self.goal()
        self.c.execute('INSERT INTO personal_goal_reviews VALUES(?,?,?,?,?)',('owner',only,'latest-old',NOW-400*DAY,'{}'))
        self.c.commit();self.purge()
        days = {r[0] for r in self.c.execute('SELECT day FROM personal_goal_reviews')}
        self.assertEqual(days, {'recent','orphan-young','latest-old'})

    def test_heartbeat_history_keeps_latest_running_and_young_orphans(self):
        active, gone = self.goal(), str(uuid.uuid4())
        for goal, ident, age, state in [(active,'a',200,'monitoring'),(active,'b',100,'running'),(active,'c',95,'needs_input'),
                                         (gone,'d',31,'monitoring'),(gone,'e',5,'monitoring')]:
            self.c.execute('INSERT INTO personal_goal_heartbeats VALUES(?,?,?,?,?,?,?)',('owner',goal,ident,NOW-age*DAY,None,state,''))
        self.c.commit();self.purge()
        # c is the latest row for the active goal, so it remains as next-check state.
        self.assertEqual({r[0] for r in self.c.execute('SELECT id FROM personal_goal_heartbeats')}, {'b','c','e'})

    def test_finished_notices_pruned_queued_and_unknown_delivery_kept(self):
        for ident, state, age in [('sent','sent',91),('cancel','cancelled',91),('super','superseded',91),
                                  ('queued','queued',300),('sending','sending',300),('fresh','sent',10)]:
            self.c.execute('INSERT INTO personal_goal_outbox(actor,id,state,created,document) VALUES(?,?,?,?,?)',('owner',ident,state,NOW-age*DAY,'{}'))
        self.c.commit();self.purge()
        self.assertEqual({r[0] for r in self.c.execute('SELECT id FROM personal_goal_outbox')}, {'queued','sending','fresh'})

    def test_reasoning_final_rows_pruned_claims_and_live_proposals_kept(self):
        active, gone = self.goal(), str(uuid.uuid4());today = int(NOW)//DAY
        for ident, goal, state, age in [('acc',active,'accepted',91),('dis',active,'discarded',91),('claim',active,'claimed',400),
                                        ('prop',active,'proposed',400),('orphan',gone,'proposed',31),('orphan-claim',gone,'claimed',400),
                                        ('young',active,'accepted',10)]:
            self.c.execute('INSERT INTO personal_goal_reasoning VALUES(?,?,?,?,?,?,?)',('owner',ident,goal,'r',today-age,state,'{}'))
        self.c.commit();self.purge()
        self.assertEqual({r[0] for r in self.c.execute('SELECT id FROM personal_goal_reasoning')}, {'claim','prop','orphan-claim','young'})

    def test_review_cards_only_pruned_for_finished_or_deleted_goals(self):
        active, done, busy, paused = self.goal(), self.goal('completed', False), self.goal('completed', False), self.goal('paused', False)
        gone = str(uuid.uuid4())
        self.c.execute("INSERT INTO personal_goal_runs VALUES('owner','open',?,'s','g','uncertain',0,'{}')",(busy,))
        for ident, goal, age in [('active',active,200),('done',done,91),('done-young',done,60),('busy',busy,200),
                                 ('paused',paused,91),('orphan',gone,31),('orphan-young',gone,5)]:
            self.c.execute('INSERT INTO personal_goal_followups VALUES(?,?,?,?,?,?)',('owner',ident,goal,'r',NOW-age*DAY,'{}'))
        self.c.commit();self.purge()
        self.assertEqual({r[0] for r in self.c.execute('SELECT id FROM personal_goal_followups')}, {'active','done-young','busy','orphan-young'})

    def run_row(self, goal, ident, state='succeeded', age=181, name='gmail.read'):
        result = {'status':'ready','items':[{'subject':'private mail body'}],'partial':False}
        data = {'operation':{'name':name,'arguments':{},'acceptance':'read_ready'},'binding':'b','plan':'p','started':1,
                'input_receipts':[],'result':result,'reason':'ready','retry_history':[{'operation':{'name':name},'result':result}]}
        self.c.execute('INSERT INTO personal_goal_runs VALUES(?,?,?,?,?,?,?,?)',
                       ('owner',ident,goal,'step','grant',state,NOW-age*DAY,self.app.seal('owner','goal-run:'+ident,data)))
        return result

    def run_data(self, ident):
        row = self.c.execute('SELECT document FROM personal_goal_runs WHERE id=?',(ident,)).fetchone()
        return self.app.unseal('owner','goal-run:'+ident,row['document'])

    def test_finished_read_runs_are_thinned_once_and_evidence_kept(self):
        done, active, busy, gone = self.goal('completed', False), self.goal(), self.goal('completed', False), str(uuid.uuid4())
        original = self.run_row(done,'done');self.run_row(gone,'gone')
        self.run_row(done,'cloud',name='cloud.command');self.run_row(done,'young',age=100)
        self.run_row(active,'active');self.run_row(busy,'busy');self.run_row(busy,'busy-open',state='uncertain')
        self.c.commit()
        self.purge()
        for ident in ('done','gone'):
            data = self.run_data(ident)
            self.assertEqual(data['result'], {'status':'ready','partial':False,'retention':'detail_pruned',
                                              'digest':hashlib.sha256(json.dumps(original,sort_keys=True).encode()).hexdigest()})
            self.assertNotIn('private mail body', json.dumps(data))
            self.assertEqual((data['operation']['name'],data['binding'],data['reason']), ('gmail.read','b','ready'))
        self.assertEqual(self.count('personal_goal_runs'), 7)
        for ident in ('cloud','young','active','busy','busy-open'):
            self.assertEqual(self.run_data(ident)['result'], original)
        self.assertEqual(dict(self.c.execute('SELECT id,outcome FROM personal_goal_run_retention').fetchall()),
                         {'done':'detail_pruned','gone':'detail_pruned','cloud':'evidence_kept'})
        self.assertEqual(retention.thin_runs(self.app, self.c, NOW), 0)

    def test_batches_are_bounded_and_kept_rows_do_not_starve_the_scan(self):
        for i in range(retention.BATCH*2+200):
            self.c.execute('INSERT INTO personal_goal_outbox(actor,id,state,created,document) VALUES(?,?,?,?,?)',('owner',f'n{i:05}','sent',NOW-100*DAY,'{}'))
        self.c.commit()
        self.assertEqual([retention.prune_notices(self.c, NOW) for _ in range(4)], [retention.BATCH, retention.BATCH, 200, 0])
        active, done = self.goal(), self.goal('completed', False)
        for i in range(retention.RUN_BATCH):self.run_row(active, f'a{i:04}')
        self.run_row(done, 'z-done');self.c.commit()
        self.assertEqual(retention.thin_runs(self.app, self.c, NOW), 0)
        self.assertEqual(retention.thin_runs(self.app, self.c, NOW), 1)
        self.assertEqual(self.run_data('z-done')['result']['retention'], 'detail_pruned')

    def test_evidence_and_authorization_tables_are_untouched(self):
        gone = str(uuid.uuid4())
        self.c.execute("INSERT INTO personal_goal_grants VALUES('owner',?,'g',0,'{}')",(gone,))
        self.c.execute("INSERT INTO personal_goal_execution VALUES('owner','turn',?,'s','accepted','{}')",(gone,))
        self.c.execute("INSERT INTO personal_goal_reports VALUES('owner','rep',?,'g','ready',0,'{}')",(gone,))
        tables = [r[0] for r in self.c.execute("SELECT name FROM sqlite_master WHERE type='table'")]
        before = {t:self.count(t) for t in tables if t not in ('personal_goal_retention_cursor','personal_goal_run_retention')}
        self.c.commit();self.purge()
        self.assertEqual({t:self.count(t) for t in before}, before)


if __name__ == '__main__':
    unittest.main()
