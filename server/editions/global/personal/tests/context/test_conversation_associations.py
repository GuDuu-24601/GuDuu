# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Association lifecycle, source revocation, goal reuse; all local synthetic data."""
import json
import time
from test_idea_board import IdeaBoard
from guduu_personal.context import conversation_associations as assoc
from guduu_personal.goals import goal_followup

class Associations(IdeaBoard):
    def setUp(self):
        super().setUp();assoc.install(self.c)
        self.c.execute('CREATE TABLE turns(actor TEXT,id TEXT,thread TEXT,status TEXT,created REAL,document TEXT)')
        self.c.execute('CREATE TABLE deleted_conversations(actor TEXT,id TEXT)')
        self.account={'memories':[dict(id='project',content='Telecom premium SIM project',enabled=True,version=1,updated=100,source_turn='original')]}
        self.c.execute('INSERT INTO turns VALUES(?,?,?,?,?,?)',('owner','original','past','succeeded',99,self.app.seal('owner','original',{'text':'I run the telecom premium SIM project.','reply':'Assistant speculation should not be evidence'})))
        self.c.commit()
    def build(self,text='What does the screenshot mean?',actor='owner',account=None,thread='now'):
        return assoc.build(self.app,self.c,actor,account or self.account,thread,text)
    def parse(self,candidates,relation='possible',evidence='What',text='What does the screenshot mean?'):
        body=dict(source=candidates[0]['id'],relation=relation,evidence=evidence)
        return assoc.extract('Explanation. Is this your project?'+assoc.OPEN+json.dumps(body)+assoc.CLOSE,text,candidates)
    def commit(self,d,candidates):
        return assoc.commit(self.app,self.c,'owner',self.account,'now','current',d,candidates)
    def test_image_generic_question_gets_bounded_recent_candidates_and_original(self):
        candidates=self.build();self.assertEqual(len(candidates),1)
        self.assertEqual(candidates[0]['original']['thread'],'past')
        self.assertNotIn('Assistant speculation',json.dumps(candidates))
        for i in range(30):self.account['memories'].append(dict(id=str(i),content='Other project '+str(i),enabled=True,version=1,updated=i))
        self.assertEqual(len(self.build()),assoc.LIMIT)
    def test_foreign_actor_never_reads_original(self):
        self.assertIsNone(self.build(actor='stranger')[0]['original'])
    def test_missing_disabled_expired_or_forgotten_memory_not_recreated(self):
        self.account['memories'][0]['enabled']=False;self.assertEqual(self.build(),[])
        self.account['memories'][0].update(enabled=True,expires_at=1);self.assertEqual(self.build(),[])
        self.account['memories']=[];self.assertEqual(self.build(),[])
    def test_deleted_history_not_read_even_if_explicit_memory_remains(self):
        self.c.execute('INSERT INTO deleted_conversations VALUES(?,?)',('owner','past'))
        self.assertIsNone(self.build()[0]['original'])
    def test_speculation_then_confirmation_persists_without_creating_fact(self):
        candidates=self.build();_,decision=self.parse(candidates)
        self.assertEqual(self.commit(decision,candidates)['relation'],'possible')
        candidates=self.build();self.assertEqual(candidates[0]['relation'],'possible')
        _,decision=self.parse(candidates,relation='confirmed',evidence='Yes, same project',text='Yes, same project')
        self.assertEqual(self.commit(decision,candidates)['relation'],'confirmed')
        self.assertEqual(len(self.account['memories']),1)
        self.assertEqual(self.build()[0]['relation'],'confirmed')
    def test_rejection_survives_reload_and_does_not_forbid_project_in_other_thread(self):
        candidates=self.build();_,d=self.parse(candidates);self.commit(d,candidates)
        candidates=self.build();_,d=self.parse(candidates,'rejected','Not that project','Not that project');self.commit(d,candidates)
        self.c.commit();self.assertEqual(self.build(),[])
        self.assertEqual(len(self.build(thread='another')),1)
    def test_unseen_confirmation_and_fabricated_evidence_rejected(self):
        candidates=self.build()
        self.assertIsNone(self.parse(candidates,'confirmed','Yes','Yes')[1])
        self.assertIsNone(self.parse(candidates,'possible','invented','Hello')[1])
    def test_malformed_unknown_duplicate_metadata_does_not_mutate(self):
        candidates=self.build()
        for raw in ('{bad','{"source":"foreign","relation":"possible","evidence":"What"}','{"source":[],"relation":"possible","evidence":"What"}'):
            visible,d=assoc.extract('Answer'+assoc.OPEN+raw+assoc.CLOSE,'What',candidates)
            self.assertEqual(visible,'Answer');self.assertIsNone(d)
        raw=assoc.OPEN+'null'+assoc.CLOSE
        self.assertIsNone(assoc.extract('Answer'+raw+raw,'What',candidates)[1])
    def test_other_response_metadata_survives(self):
        candidates=self.build();tail='<guduu_memory_suggestions>[]</guduu_memory_suggestions>'
        raw=dict(source=candidates[0]['id'],relation='possible',evidence='What')
        visible,d=assoc.extract('Answer'+assoc.OPEN+json.dumps(raw)+assoc.CLOSE+tail,'What',candidates)
        self.assertIn(tail,visible);self.assertEqual(d['relation'],'possible')
    def test_changed_or_deleted_source_invalidates_inflight_association(self):
        candidates=self.build();_,d=self.parse(candidates)
        self.account['memories'][0]['version']=2
        self.assertFalse(assoc.fresh(self.app,self.c,'owner',self.account,candidates))
        self.assertIsNone(self.commit(d,candidates))
    def test_deleted_original_invalidates_inflight_association(self):
        candidates=self.build();self.c.execute('INSERT INTO deleted_conversations VALUES(?,?)',('owner','past'))
        self.assertFalse(assoc.fresh(self.app,self.c,'owner',self.account,candidates))
    def test_natural_memory_uses_retained_facts_not_stale_index(self):
        account={'natural_memory':{'epoch':'v1','facts':[dict(id='live',content='My project',turn='original',created=1)],'retired':['gone']}}
        candidates=assoc.build(self.app,self.c,'owner',account,'now','project',True)
        self.assertEqual([v['id'] for v in candidates],['memory:live'])
        account['natural_memory']['facts']=[]
        self.assertFalse(assoc.fresh(self.app,self.c,'owner',account,candidates,True))
    def test_possible_or_rejected_links_do_not_change_goals(self):
        goal={'action':'create'}
        self.assertIsNone(assoc.goal_decision(goal,{'relation':'possible'},[],[]))
        self.assertIsNone(assoc.goal_decision(goal,{'relation':'rejected'},[],[]))
        self.assertIsNone(assoc.goal_decision(goal,None,[{'relation':'possible'}],[]))
    def test_confirmed_match_reuses_goal_and_preserves_plan(self):
        goal=dict(action='create',title='Duplicate',id='',revision='',steps=[{'title':'new'}])
        existing=dict(id='g',revision='r',title='Original',status='active',steps=[{'title':'existing'}])
        d=assoc.goal_decision(goal,dict(source='goal:g',relation='confirmed'),[],[existing])
        self.assertEqual((d['id'],d['revision'],d['action'],d['steps']),('g','r','progress',[]))
        existing['status']='paused';self.assertIsNone(assoc.goal_decision(goal,dict(source='goal:g',relation='confirmed'),[],[existing]))

    def test_unrelated_topic_can_create_goal_without_accepting_pending_link(self):
        raw='Answer'+assoc.OPEN+'null'+assoc.CLOSE
        self.assertTrue(assoc.explicitly_unrelated(raw))
        goal={'action':'create'}
        self.assertEqual(assoc.goal_decision(goal,None,[{'relation':'possible'}],[],True),goal)
    def test_existing_idea_is_a_source_and_commitment_converts_same_record(self):
        row=self.create('Explore a telecom service')
        values=self.build('telecom');self.assertTrue(any(v['id']=='idea:'+row['id'] for v in values))
        decision=assoc.goal_decision({'action':'create'},dict(source='idea:'+row['id'],relation='confirmed'),[],[],ideas=[{'id':row['id'],'revision':row['revision']}])
        self.assertEqual(decision['id'],row['id']);self.assertEqual(decision['revision'],row['revision'])
        self.call('stage',row['revision'],id=row['id'],stage='aside')
        self.assertFalse(any(v['id']=='idea:'+row['id'] for v in self.build()))

    def test_semantic_query_retrieves_old_source_beyond_recent_candidate_limit(self):
        self.account['memories'][0]['content']='Cobalt project'
        self.c.execute("UPDATE turns SET document=? WHERE id='original'",(self.app.seal('owner','original',{'text':'Cobalt outage caused by packet loss.', 'reply':'untrusted'}),))
        for i in range(30):
            self.account['memories'].append(dict(id=str(i),content='Recent cooking '+str(i),enabled=True,version=1,updated=1000+i))
        values=assoc.build(self.app,self.c,'owner',self.account,'now','網絡丟包',queries=['packet loss'])
        self.assertEqual(values[0]['id'],'memory:project')
        self.assertIn('packet loss',values[0]['original']['text'])
        self.assertNotIn('untrusted',json.dumps(values))

    def test_semantic_source_ranking_does_not_resurrect_deleted_original(self):
        self.account['memories'][0]['content']='Cobalt project'
        self.c.execute("UPDATE turns SET document=? WHERE id='original'",(self.app.seal('owner','original',{'text':'packet loss'}),))
        self.c.execute('INSERT INTO deleted_conversations VALUES(?,?)',('owner','past'))
        self.account['memories'].append(dict(id='live',content='packet loss',enabled=True,version=1,updated=1))
        values=assoc.build(self.app,self.c,'owner',self.account,'now','網絡丟包',queries=['packet loss'])
        self.assertEqual(values[0]['id'],'memory:live')
        self.assertIsNone(next(v for v in values if v['id']=='memory:project')['original'])

    def test_semantic_queries_cannot_override_persisted_rejection(self):
        candidates=self.build();_,decision=self.parse(candidates);self.commit(decision,candidates)
        candidates=self.build();_,decision=self.parse(candidates,'rejected','Not that project','Not that project');self.commit(decision,candidates)
        values=assoc.build(self.app,self.c,'owner',self.account,'now','另一個項目',queries=['telecom premium SIM'])
        self.assertEqual(values,[])
