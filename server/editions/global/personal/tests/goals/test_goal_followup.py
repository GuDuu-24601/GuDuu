# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
import uuid
from test_idea_board import IdeaBoard
from guduu_personal.goals import goal_followup as goals

class GoalFollowupTests(IdeaBoard):
    def setUp(self):
        super().setUp();goals.install(self.c);self.c.commit()
    def decision(self,**kw):return dict(action='create',id='',revision='',title='Ship report',evidence='Please finish my report',next_step='Draft the introduction',completion_criteria='Report delivered',steps=[dict(title='Draft the introduction',criteria='Draft exists',owner='user',depends_on=[])],**kw)
    def create_goal(self):
        with self.app.database() as c:
            ident=goals.apply(self.app,c,'owner','thread','turn','Please finish my report',self.decision(),now=100)
        return ident
    def test_context_reports_persisted_daily_review_not_query_time(self):
        ident = self.create_goal()
        initial = goals.context(self.app, self.c, 'owner', 'another-thread')[0]
        self.assertIsNone(initial['last_daily_review'])
        self.assertEqual(initial['status'], 'active')
        first = 43200 + goals.DAY
        second = first + goals.DAY
        goals.tick(self.app, first)
        goals.tick(self.app, second)
        current = goals.context(self.app, self.c, 'owner', 'another-thread')[0]
        self.assertEqual(current['id'], ident)
        self.assertEqual(current['last_daily_review']['created'], second)
        self.assertEqual(current['last_daily_review']['day'], '1970-01-03')
        self.assertEqual(goals.context(self.app, self.c, 'other', 'another-thread'), [])
        compact = goals.prompt([current], compact=True)
        self.assertIn('last_daily_review', compact)
        self.assertIn(str(second), compact)
        self.assertNotIn('history_checked', compact)

    def test_finished_steps_do_not_remove_active_goal_from_context(self):
        ident = self.create_goal()
        item = self.rows()[0]
        step = item['goal']['milestones'][0]
        self.call('milestone', item['revision'], id=ident, milestone_id=step['id'],
                  title=step['title'], completed=True)
        value = goals.context(self.app, self.c, 'owner', 'thread')[0]
        self.assertEqual(value['status'], 'active')
        self.assertTrue(all(s['completed'] for s in value['steps']))
        self.assertTrue(value['followup_enabled'])
        self.assertIn('completed steps do not make an active goal completed', goals.prompt([value]))
    def insert_goal(self,status,updated,followup=True):
        ident=str(uuid.uuid4())
        value={'id':ident,'text':'t','created':1,'stage':'converted','goal':{'id':ident,'title':status+str(updated),'status':status,'created':1,'updated':updated,'followup_enabled':followup,'milestones':[]}}
        self.c.execute('INSERT INTO personal_ideas VALUES(?,?,?,?)',('owner',ident,'r',self.app.seal('owner',goals.idea_board.KIND+ident,value)))
        return ident
    def test_context_never_drops_active_goals_for_completed_ones(self):
        active=[self.insert_goal('active',n) for n in range(30)]
        paused=[self.insert_goal('active',1000+n,followup=False) for n in range(5)]
        done=[self.insert_goal('completed',2000+n) for n in range(goals.CONTEXT_LIMIT)]
        self.c.commit()
        listed=[g['id'] for g in goals.context(self.app,self.c,'owner','thread')]
        self.assertEqual(len(listed),goals.CONTEXT_LIMIT)
        self.assertEqual(set(listed[:30]),set(active))
        # Most recently updated unfinished goal first, deterministically.
        self.assertEqual(listed[0],active[-1])
        self.assertEqual(listed,[g['id'] for g in goals.context(self.app,self.c,'owner','thread')])
        self.assertEqual(listed[30:35],done[::-1][:5])
    def test_one_bad_actor_does_not_roll_back_other_daily_reviews(self):
        ident=self.create_goal()
        # A corrupt row for another owner raises during that owner's review.
        self.c.execute('INSERT INTO personal_ideas VALUES(?,?,?,?)',('bad',str(uuid.uuid4()),'r',self.app.seal('someone','wrong','{}')));self.c.commit()
        day=43200+goals.DAY
        with self.assertLogs(goals.LOG,'WARNING') as logs:
            self.assertEqual(goals.tick(self.app,day),1)
        self.assertEqual(logs.output,['WARNING:'+goals.LOG.name+':daily_review_actor_failed ValueError'])
        self.assertEqual([tuple(r) for r in self.c.execute('SELECT actor,goal FROM personal_goal_reviews')],[('owner',ident)])
        self.assertEqual(goals.tick(self.app,day+60),0)
        self.assertEqual(self.c.execute('SELECT count(*) FROM personal_goal_reviews').fetchone()[0],1)
    def test_goal_from_chat_is_idempotent_and_scoped(self):
        ident=self.create_goal();self.assertEqual(ident,self.create_goal());self.assertEqual(len(self.rows()),1)
        self.assertEqual(goals.context(self.app,self.c,'other','thread'),[])
        self.assertEqual(len(goals.context(self.app,self.c,'owner','other-thread')),1)
    def test_completed_requires_user_evidence_and_stops_followup(self):
        ident=self.create_goal();g=self.rows()[0]
        decision=self.decision();decision.update(action='complete',id=ident,revision=g['revision'],evidence='It is finished')
        with self.app.database() as c:self.assertIsNone(goals.apply(self.app,c,'owner','thread','two','Not finished yet',decision,now=200))
        self.assertEqual(goals.tick(self.app,43200+goals.DAY),1);self.assertEqual(goals.tick(self.app,43200+goals.DAY*3),1)
        decision['step_updates']=[dict(id=g['goal']['milestones'][0]['id'],completed=True,evidence='It is finished')]
        with self.app.database() as c:goals.apply(self.app,c,'owner','thread','two','It is finished',decision,now=300)
        self.assertEqual(self.rows()[0]['goal']['status'],'completed')
        self.assertEqual(goals.inbox(self.app,self.c,'owner','thread'),[])
    def test_trivial_replies_do_not_complete_steps_or_goals(self):
        ident=self.create_goal();g=self.rows()[0];step=g['goal']['milestones'][0]['id']
        for text,evidence in [('ok','o'),('ok','ok'),('好的','好'),('yes','yes'),('It was abandoned','done'),('Okay!','Okay')]:
            decision=self.decision();decision.update(action='progress',id=ident,revision=g['revision'],evidence=evidence,
                                                     step_updates=[dict(id=step,completed=True,evidence=evidence)])
            with self.subTest(text=text),self.app.database() as c:
                self.assertIsNone(goals.apply(self.app,c,'owner','thread','ack',text,decision,now=200))
        self.assertFalse(self.rows()[0]['goal']['milestones'][0]['completed'])
        decision=self.decision();decision.update(action='progress',id=ident,revision=g['revision'],evidence='draft is done',
                                                 step_updates=[dict(id=step,completed=True,evidence='draft is done')])
        with self.app.database() as c:goals.apply(self.app,c,'owner','thread','real','The draft is done.',decision,now=210)
        g=self.rows()[0];self.assertTrue(g['goal']['milestones'][0]['completed'])
        decision=self.decision();decision.update(action='complete',id=ident,revision=g['revision'],evidence='ok')
        with self.app.database() as c:goals.apply(self.app,c,'owner','thread','ack2','ok',decision,now=220)
        g=self.rows()[0]
        self.assertEqual((g['goal']['status'],g['goal']['completion_blocked']),('active','outcome_confirmation_required'))
        decision.update(revision=g['revision'],evidence='report was delivered')
        with self.app.database() as c:goals.apply(self.app,c,'owner','thread','final','The report was delivered to the client.',decision,now=230)
        self.assertEqual(self.rows()[0]['goal']['status'],'completed')
    def test_chinese_confirmation_is_meaningful_evidence(self):
        self.assertTrue(goals.grounded('已完成','報告已完成'))
        self.assertFalse(goals.grounded('完','報告完'))
    def test_progress_revises_next_step_and_no_early_followup(self):
        ident=self.create_goal();g=self.rows()[0];d=self.decision();d.update(action='progress',id=ident,revision=g['revision'],evidence='Draft done',next_step='Check figures')
        with self.app.database() as c:goals.apply(self.app,c,'owner','thread','two','Draft done',d,now=1000)
        self.assertEqual(goals.tick(self.app,100+goals.DAY),0)
        self.assertEqual(goals.tick(self.app,43200+goals.DAY),1)
        self.assertEqual(goals.inbox(self.app,self.c,'owner','thread')[0]['next_step'],'Draft the introduction')
    def test_review_card_survives_a_later_goal_save_but_not_pause_or_delete(self):
        ident=self.create_goal()
        self.assertEqual(goals.tick(self.app,43200+goals.DAY),1)
        g=self.rows()[0];d=self.decision();d.update(action='progress',id=ident,revision=g['revision'],evidence='Draft done',next_step='Check figures')
        with self.app.database() as c:goals.apply(self.app,c,'owner','thread','two','Draft done',d,now=43300+goals.DAY)
        cards=goals.inbox(self.app,self.c,'owner','thread')
        self.assertEqual([card['goal'] for card in cards],[ident])
        g=self.rows()[0];d.update(action='pause',revision=g['revision'],evidence='Draft done')
        with self.app.database() as c:goals.apply(self.app,c,'owner','thread','three','Draft done',d,now=43400+goals.DAY)
        self.assertEqual(self.rows()[0]['goal']['status'],'paused')
        self.assertEqual(goals.inbox(self.app,self.c,'owner','thread'),[])
        g=self.rows()[0];d.update(action='resume',revision=g['revision'])
        with self.app.database() as c:goals.apply(self.app,c,'owner','thread','four','Draft done',d,now=43500+goals.DAY)
        self.assertEqual(len(goals.inbox(self.app,self.c,'owner','thread')),1)
        self.c.execute('DELETE FROM personal_ideas');self.c.commit()
        self.assertEqual(goals.inbox(self.app,self.c,'owner','thread'),[])
    def test_stale_revision_and_foreign_actor_do_not_mutate(self):
        ident=self.create_goal();d=self.decision();d.update(action='pause',id=ident,revision='stale')
        with self.app.database() as c:self.assertIsNone(goals.apply(self.app,c,'owner','thread','two','Please finish my report',d))
        d['revision']=self.rows()[0]['revision']
        with self.app.database() as c:self.assertIsNone(goals.apply(self.app,c,'other','foreign','two','Please finish my report',d))
    def test_manual_completion_and_pause(self):
        ident=self.create_goal();item=self.rows()[0]
        with self.assertRaises(self.app.Rejected):self.call('goal_state',item['revision'],id=ident,status='completed')
        step=item['goal']['milestones'][0]
        item=self.call('milestone',item['revision'],id=ident,milestone_id=step['id'],title=step['title'],completed=True)['idea']
        self.call('goal_state',item['revision'],id=ident,status='completed')
        self.assertEqual(self.rows()[0]['goal']['status'],'completed');self.assertEqual(goals.tick(self.app,999999),0)

    def test_confirm_saved_timer_uses_original_turn_and_checks_scope(self):
        from guduu_personal.execution import saved_wait_draft
        from guduu_personal.goals import goal_automation
        goal_automation.install(self.c)
        text = 'Wait 1800 seconds'
        goal = dict(self.decision(), action='draft', evidence=text,
                    steps=[dict(title=text, criteria='Wait elapsed', owner='ai', depends_on=[])])
        doc = dict(text=text, goal_planning={'goal':goal})
        self.c.execute('CREATE TABLE turns(id,actor,thread,status,document)')
        self.c.execute('CREATE TABLE deleted_conversations(id,actor)')
        self.c.execute('INSERT INTO turns VALUES(?,?,?,?,?)',('turn','owner','thread','succeeded',self.app.seal('owner','turn',doc)))
        view = saved_wait_draft.project(doc)
        account = dict(thread='thread', revision='r')
        body = dict(action='confirm_saved_wait_draft', id='turn', digest=view['digest'], **account)
        for actor, request in [('other',body), ('owner',dict(body,digest='changed'))]:
            with self.assertRaises(self.app.Rejected):
                saved_wait_draft.confirm(self.app,self.c,actor,account,request)
        saved_wait_draft.confirm(self.app,self.c,'owner',account,body)
        with self.assertRaises(self.app.Rejected):
            saved_wait_draft.confirm(self.app,self.c,'owner',account,body)
        rows=self.rows()
        self.assertEqual(len(rows),1)
        self.assertEqual(rows[0]['goal']['source_turn'],'turn')
        self.assertEqual(rows[0]['goal']['milestones'][0]['operation']['arguments'],{'seconds':'1800'})
        self.assertEqual(self.c.execute('SELECT count(*) FROM personal_goal_runs').fetchone()[0],0)
