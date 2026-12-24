# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Daily brief composition, delivery content and the Main AI read view."""
import unittest
from unittest.mock import patch
import test_goal_automation as fixture
from guduu_personal.goals import goal_brief
from guduu_personal.goals import goal_followup
from guduu_personal.goals import goal_notifications as notices


def step(title, owner='user', depends_on=()):
    return dict(title=title, criteria=title + ' done', owner=owner, depends_on=list(depends_on))


class Brief(unittest.TestCase):
    def setUp(self):fixture.GoalAutomation.setUp(self)
    tearDown=fixture.GoalAutomation.tearDown

    def goal(self, turn, title, steps, now=None):
        decision=dict(action='create',id='',revision='',title=title,evidence=title,next_step='',
                      completion_criteria=title+' finished',steps=steps)
        ident=goal_followup.apply(self.app,self.c,'owner','thread',turn,title,decision,
                                  now=self.now-2*goal_followup.DAY if now is None else now)
        self.c.commit()
        return ident

    def update(self, ident, change):
        with self.app.database() as c:
            _,record=fixture.flow.load(self.app,c,'owner',ident)
            change(record['goal'])
            goal_followup.save(self.app,c,'owner',record)

    def compose(self, since=None):
        with self.app.database() as c:
            return goal_brief.compose(self.app,c,'owner',self.now,since)

    def test_groups_goals_by_what_they_need_next(self):
        mine=self.goal('t1','Write report',[step('Draft introduction')])
        done=self.goal('t2','Plan trip',[step('Book hotel'),step('Pack bags',owner='ai',depends_on=[0])])
        self.update(done,lambda g:g['milestones'][0].update(completed=True,completion_evidence={'source':'user','at':self.now-600}))
        finished=self.goal('t3','Renew passport',[step('Submit form')])
        self.update(finished,lambda g:g['milestones'][0].update(completed=True,completion_evidence={'source':'user','at':self.now-3*goal_followup.DAY}))
        blocked=self.goal('t4','Fix bike',[step('Order part')])
        self.update(blocked,lambda g:g.update(blocker='Part out of stock'))
        paused=self.goal('t5','Learn piano',[step('Find teacher')])
        self.update(paused,lambda g:g.update(status='paused',followup_enabled=False))
        brief=self.compose()
        needs={i['goal']:i for i in brief['sections']['needs_you']}
        self.assertEqual(needs[mine]['reason'],'your_step')
        self.assertEqual(needs[mine]['step'],'Draft introduction')
        self.assertEqual(needs[finished]['reason'],'confirm_outcome')
        self.assertEqual(needs[blocked]['blocker'],'Part out of stock')
        self.assertEqual([i['goal'] for i in brief['sections']['progress']],[done])
        self.assertEqual(brief['sections']['progress'][0]['step'],'Book hotel')
        everything=[i['goal'] for items in brief['sections'].values() for i in items]
        self.assertNotIn(paused,everything)
        self.assertEqual(brief['counts'],{'needs_you':3,'progress':1,'working':0,'waiting':0})

    def test_progress_needs_verified_evidence_after_the_previous_brief(self):
        ident=self.goal('t1','Plan trip',[step('Book hotel'),step('Pack bags',owner='ai',depends_on=[0])])
        self.update(ident,lambda g:g['milestones'][0].update(completed=True,completion_evidence={'source':'model_claim','at':self.now-60}))
        self.assertEqual(self.compose()['sections']['progress'],[])
        self.update(ident,lambda g:g['milestones'][0].update(completion_evidence={'source':'user','at':self.now-60}))
        self.assertEqual(len(self.compose()['sections']['progress']),1)
        self.assertEqual(self.compose(since=self.now-30)['sections']['progress'],[])

    def test_no_open_goals_means_no_brief(self):
        self.assertIsNone(self.compose())
        with self.app.database() as c:
            self.assertEqual(goal_brief.model_view(self.app,c,'owner',self.now),{'state':'no_open_goals'})

    def test_render_uses_owner_language_and_bounds_each_section(self):
        for n in range(goal_brief.SECTION_LIMIT+2):
            self.goal('t'+str(n),'Goal '+str(n),[step('Step '+str(n))])
        brief=self.compose()
        english=goal_brief.render(brief,'en')
        self.assertIn('Needs you ('+str(goal_brief.SECTION_LIMIT+2)+')',english)
        self.assertIn('…and 2 more',english)
        self.assertEqual(english.count('• '),goal_brief.SECTION_LIMIT)
        for language in ('zh-Hant','ja','ko'):
            text=goal_brief.render(brief,language)
            self.assertNotIn('Needs you',text)
            self.assertIn('Goal ',text)
        self.assertEqual(goal_brief.render(brief,'unknown'),english)
        self.assertEqual(set(goal_brief.strings()),{'en','zh-Hant','ja','ko'})
        keys=set(goal_brief.strings()['en'])
        self.assertTrue(all(set(table)==keys for table in goal_brief.strings().values()))

    def test_daily_delivery_sends_the_brief_and_retries_identical_content(self):
        import httpx
        self.goal('t1','Write report',[step('Draft introduction')])
        with self.app.database() as c:notices.enqueue(self.app,c,'owner','daily:brief','daily')
        with patch.object(notices.httpx,'Client') as client:
            http=client.return_value.__enter__.return_value
            http.put.side_effect=httpx.ReadTimeout('timeout')
            notices.tick(self.app,self.now)
            # A goal created after the first attempt does not change the retried brief.
            self.goal('t2','Plan trip',[step('Book hotel')],now=self.now)
            http.put.side_effect=None;http.put.return_value.json.return_value={'event_id':'$brief'}
            self.assertEqual(notices.tick(self.app,self.now+60),1)
            first,second=http.put.call_args_list
        self.assertEqual(first,second)
        notice=second.kwargs['json']
        self.assertIn('Write report — your step: Draft introduction',notice['body'])
        self.assertNotIn('Plan trip',notice['body'])
        self.assertEqual(notice['co.guduu.goal_reminder.v1']['brief']['counts']['needs_you'],1)
        with self.app.database() as c:
            self.assertIsNotNone(goal_brief.previous_brief_at(self.app,c,'owner'))
            view=goal_brief.model_view(self.app,c,'owner',self.now+120)
        self.assertEqual(view['state'],'ready')
        self.assertEqual(view['brief']['counts']['needs_you'],2)

    def test_brief_is_owner_scoped(self):
        self.goal('t1','Write report',[step('Draft introduction')])
        with self.app.database() as c:
            self.assertIsNone(goal_brief.compose(self.app,c,'another',self.now))


if __name__ == '__main__':
    unittest.main()
