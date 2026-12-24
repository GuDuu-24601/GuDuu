# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Cross-service acceptance fixtures; no external providers, model spending or writes."""
import json
import time
import unittest
from unittest.mock import patch
import test_goal_automation as fixture
from guduu_personal.goals import goal_investigation as reports
from guduu_personal.goals import goal_automation as flow
from guduu_personal.goals import goal_operations as ops
from guduu_personal.goals import goal_followup
from guduu_personal.billing import task_budget


class EvidenceDelivery(unittest.TestCase):
    def test_existing_and_new_reports_keep_verified_labels_without_replaying_reads(self):
        receipts = [dict(id='m',operation='gmail.read',result=dict(partial=True,items=[
            dict(subject='Sign-in verification code 123456', snippet='Use 123456'),
            dict(subject='Project / PR approved',snippet='Approved yesterday')])),
            dict(id='d',operation='dropbox.list',result=dict(items=[dict(title='Shared folder')]))]
        draft = dict(summary='PRs are awaiting merge. Your code is 123456.',evidence_ids=['m','d'],followups=[])
        self.assertNotIn('123456',reports.prompt(receipts))
        safe = reports.verified_report(draft, receipts)
        self.assertEqual(safe,reports.outcome(json.dumps(draft),receipts))
        self.assertIn('Project / PR approved',safe['summary'])
        self.assertIn('Shared folder',safe['summary'])
        self.assertNotIn('123456',str(safe))
        self.assertNotIn('awaiting merge',safe['summary'])
        self.assertEqual(safe['evidence_ids'],['m','d'])
        self.assertEqual(receipts[0]['result']['items'][0]['snippet'],'Use 123456')
        self.assertEqual(safe,reports.verified_report(safe,receipts))


class Investigation(unittest.TestCase):
    setUpBase = fixture.GoalAutomation.setUp
    tearDown = fixture.GoalAutomation.tearDown
    create = fixture.GoalAutomation.create
    goal_value = fixture.GoalAutomation.goal_value

    def setUp(self):
        self.setUpBase()
        self.now=time.time()
        self.app.metering_available=lambda actor:True
        self.app.model_settings=lambda *a,**kw:{}
        self.app.account=lambda c,a:{'enabled':True,'thread':'thread','name':'GuDuu'}
        self.create()
        self.c.execute('INSERT INTO turns VALUES(?,?,?,?,?,?)',('owner','turn','thread','succeeded',self.now,'{}'));self.c.commit()
        self.model_calls=0
        async def generate(*a,**kw):
            self.model_calls+=1
            receipts=json.loads(kw['cooperation_prompt'].split('Receipts:\n')[1])
            return json.dumps(dict(summary='Mail mentions an unpaid invoice. Dropbox contains an invoice filename; its content was not read.', evidence_ids=[r['id'] for r in receipts], followups=[dict(title='Verify invoice',completion_criteria='Invoice amount checked against the original',steps=[dict(title='Inspect original invoice',criteria='Amount verified',owner='user',depends_on=[])])])),{}
        self.app.generate=generate

    def approve(self):
        row,_=flow.load(self.app,self.c,'owner',self.goal)
        flow.approve(self.app,'owner',dict(action='goal_automation',goal=self.goal,revision=row['revision'],enabled=True,max_actions=5,finish='review',synthesize=True))

    def read_all(self):
        self.approve()
        with patch.object(ops,'run',return_value={'status':'ready','items':[{'subject':'Invoice'}],'partial':False}) as run:
            for n in range(3):flow.tick(self.app,self.now+n)
            self.assertEqual(run.call_count,2)

    def report(self):return reports.projection(self.app,self.c,'owner')[0]
    def call(self,action,**kw):
        event=self.report()
        return reports.handle(self.app,'owner',dict(action=action,report=event['id'],revision=event['revision'],**kw))

    def test_cross_service_summary_then_explicit_followup_exactly_once(self):
        self.read_all();self.assertEqual(self.goal_value()['status'],'active')
        self.assertEqual(reports.tick(self.app),1);self.assertEqual(reports.tick(self.app),0)
        result=self.call('goal_report_read')['goal_report']
        self.assertIn('not read',result['summary']);self.assertEqual(len(result['sources']),2)
        self.assertEqual(self.c.execute('SELECT count(*) FROM personal_ideas').fetchone()[0],1)
        created=self.call('goal_report_accept',index=0,consent=True)
        self.assertFalse(created['execution_authorized'])
        self.assertEqual(created,self.call('goal_report_accept',index=0,consent=True))
        self.assertEqual(self.c.execute('SELECT count(*) FROM personal_ideas').fetchone()[0],2)
        self.assertEqual(self.model_calls,1)
        self.assertEqual(self.goal_value()['status'],'active')

    def test_legacy_grant_does_not_synthesize(self):
        fixture.GoalAutomation.approve(self)
        with patch.object(ops,'run',return_value={'status':'ready','items':[]}):
            for n in range(3):flow.tick(self.app,self.now+n)
        self.assertEqual(reports.tick(self.app),0);self.assertEqual(self.model_calls,0)

    def test_unknown_child_blocks_parent_resume_even_with_consent(self):
        self.read_all()
        async def fail(*args, **kwargs):
            raise TimeoutError()
        self.app.generate = fail
        reports.tick(self.app)
        row = self.c.execute("SELECT * FROM personal_goal_reports").fetchone()
        data = self.app.unseal("owner", "goal-report:"+row["id"], row["document"])
        data["children"] = {"0": {"state": "uncertain"}}
        reports.store(self.app, self.c, "owner", row, data, "uncertain")
        self.c.commit()
        with self.assertRaises(self.app.Rejected):
            self.call("goal_report_resume", consent=True)
        self.assertEqual(reports.tick(self.app), 0)
        self.assertEqual(self.report()["state"], "uncertain")

    def test_unknown_model_not_replayed_until_explicit_retry(self):
        self.read_all()
        async def fail(*a,**k):raise TimeoutError()
        original=self.app.generate;self.app.generate=fail
        reports.tick(self.app);self.assertEqual(self.report()['state'],'uncertain')
        self.app.generate=original
        for _ in range(3):reports.tick(self.app)
        self.assertEqual(self.model_calls,0)
        self.call('goal_report_resume',consent=True)
        with patch.object(ops,'run') as provider:reports.tick(self.app);provider.assert_not_called()
        self.assertEqual(self.model_calls,1)

    def test_pause_while_model_running_discards_result_and_never_replays(self):
        self.read_all();original=self.app.generate
        async def pause(*a,**kw):
            result=await original(*a,**kw)
            _,record=flow.load(self.app,self.c,'owner',self.goal);record['goal']['status']='paused';goal_followup.save(self.app,self.c,'owner',record);self.c.commit()
            return result
        self.app.generate=pause;reports.tick(self.app)
        self.assertEqual(self.report()['state'],'uncertain')
        self.assertEqual(reports.tick(self.app),0)
        with self.assertRaises(self.app.Rejected):self.call('goal_report_read')

    def test_latest_receipt_supersedes_older_valid_digest_for_every_reader(self):
        self.read_all()
        reports.tick(self.app)
        self.assertIn("summary", self.call("goal_report_read")["goal_report"])
        _, record = flow.load(self.app, self.c, "owner", self.goal)
        step = record["goal"]["milestones"][0]
        original = step["execution_evidence"][-1]
        step["execution_evidence"].append(dict(original, digest="0"*64))
        goal_followup.save(self.app, self.c, "owner", record)
        self.c.commit()
        with self.assertRaises(self.app.Rejected):
            self.call("goal_report_read")
        with self.assertRaises(self.app.Rejected):
            flow.result(self.app, "owner", dict(action="goal_automation_result", run=original["run"]))
        self.assertEqual(self.model_calls, 1)

    def test_revocation_hides_saved_analysis_and_blocks_acceptance(self):
        self.read_all();reports.tick(self.app)
        with patch.object(ops,'binding',return_value='revoked'):
            self.assertNotIn('summary',self.report())
            with self.assertRaises(self.app.Rejected):self.call('goal_report_read')
            with self.assertRaises(self.app.Rejected):self.call('goal_report_accept',index=0,consent=True)
        self.assertEqual(self.c.execute('SELECT count(*) FROM personal_ideas').fetchone()[0],1)

    def test_revocation_during_analysis_discards_output(self):
        self.read_all();original=self.app.generate
        async def revoke(*a,**kw):
            result=await original(*a,**kw);self.binding.stop();self.binding=patch.object(ops,'binding',return_value='revoked');self.binding.start();self.addCleanup(self.binding.stop);return result
        self.app.generate=revoke;reports.tick(self.app)
        self.assertEqual(self.report()['state'],'uncertain')

    def test_actor_isolation(self):
        self.read_all();reports.tick(self.app);event=self.report()
        self.assertEqual(reports.projection(self.app,self.c,'other'),[])
        with self.assertRaises(self.app.Rejected):reports.handle(self.app,'other',dict(action='goal_report_read',report=event['id'],revision=event['revision']))

    def test_source_deleted_prevents_analysis(self):
        self.read_all();self.c.execute('DELETE FROM turns');self.c.commit()
        self.assertEqual(reports.tick(self.app),0);self.assertEqual(self.model_calls,0)

    def test_partial_result_requires_review_before_analysis(self):
        self.approve()
        with patch.object(ops,'run',return_value={'status':'ready','items':[],'partial':True}):flow.tick(self.app,self.now)
        self.assertEqual(reports.tick(self.app),0);self.assertEqual(reports.projection(self.app,self.c,'owner'),[])

    def test_recovery_retries_only_failed_read_and_keeps_prior_receipt(self):
        self.approve()
        with patch.object(ops,'run',side_effect=[{'status':'ready','items':[]},{'status':'unavailable','reason':'timeout'}]):
            flow.tick(self.app,self.now);flow.tick(self.app,self.now+1)
        first=self.c.execute("SELECT document FROM personal_goal_runs WHERE state='succeeded'").fetchone()[0]
        event=next(e for e in flow.projection(self.app,self.c,'owner')['events'] if e['state']=='failed')
        flow.retry_read(self.app,'owner',dict(action='goal_automation_retry',run=event['id'],revision=event['revision'],consent=True))
        with patch.object(ops,'run',return_value={'status':'ready','items':[]}) as run:
            flow.tick(self.app,self.now+2);flow.tick(self.app,self.now+3)
            self.assertEqual(run.call_count,1)
        self.assertEqual(first,self.c.execute("SELECT document FROM personal_goal_runs WHERE id!=?",(event['id'],)).fetchone()[0])
        reports.tick(self.app);self.assertEqual(self.report()['state'],'ready')

    def test_report_schema_rejects_fabricated_sources_and_executable_proposals(self):
        base=dict(summary='summary',evidence_ids=['a'],followups=[])
        self.assertIsNone(reports.outcome(json.dumps(base),[{'id':'b'}]))
        base['followups']=[dict(title='Send',completion_criteria='Sent',steps=[dict(title='Send',criteria='Sent',owner='ai',depends_on=[],operation={'name':'cloud.command','arguments':{'workspace':'a'*32,'command':'send'},'acceptance':'exit_zero'})])]
        self.assertIsNone(reports.outcome(json.dumps(base),[{'id':'a'}]))

    def test_budget_pause_requires_explicit_resume(self):
        self.read_all()
        async def pause(*a,**kw):raise task_budget.BudgetPause({})
        self.app.generate=pause;reports.tick(self.app)
        self.assertEqual(self.report()['state'],'needs_input');self.assertEqual(reports.tick(self.app),0)

    def test_stale_running_attempt_becomes_uncertain_without_dispatch(self):
        self.read_all();row=self.c.execute('SELECT * FROM personal_goal_reports').fetchone()
        data=self.app.unseal('owner','goal-report:'+row['id'],row['document']);data['attempt']='lost'
        reports.store(self.app,self.c,'owner',row,data,'running');self.c.commit()
        self.assertEqual(reports.tick(self.app,time.time()+301),0)
        self.assertEqual(self.report()['state'],'uncertain');self.assertEqual(self.model_calls,0)

    def test_read_success_cannot_mark_goal_complete_before_analysis(self):
        from guduu_personal.goals import idea_board
        self.read_all();row,_=flow.load(self.app,self.c,'owner',self.goal)
        with self.assertRaises(self.app.Rejected):idea_board.handle(self.app,'owner',dict(action='personal_ideas',mode='goal_state',id=self.goal,revision=row['revision'],status='completed'))
        self.assertEqual(self.goal_value()['status'],'active')
        reports.tick(self.app);row,_=flow.load(self.app,self.c,'owner',self.goal)
        idea_board.handle(self.app,'owner',dict(action='personal_ideas',mode='goal_state',id=self.goal,revision=row['revision'],status='completed'))
        self.assertEqual(self.goal_value()['status'],'completed')

    def test_reauthorize_changed_connection_retains_old_receipts_and_reads_fresh(self):
        self.read_all();reports.tick(self.app)
        old=list(self.c.execute('SELECT id,document FROM personal_goal_runs'))
        row,_=flow.load(self.app,self.c,'owner',self.goal)
        with patch.object(ops,'binding',return_value='renewed'):
            flow.approve(self.app,'owner',dict(action='goal_automation',goal=self.goal,revision=row['revision'],enabled=True,max_actions=5,finish='review',synthesize=True,restart_reads=True))
            self.assertFalse(any(s['completed'] for s in self.goal_value()['milestones']))
            with patch.object(ops,'run',return_value={'status':'ready','items':[]}) as provider:
                for n in range(3):flow.tick(self.app,self.now+10+n)
                self.assertEqual(provider.call_count,2)
            reports.tick(self.app);self.assertEqual(self.report()['state'],'ready')
        for previous in old:self.assertEqual(previous['document'],self.c.execute('SELECT document FROM personal_goal_runs WHERE id=?',(previous['id'],)).fetchone()[0])
        self.assertEqual(self.c.execute('SELECT count(*) FROM personal_goal_reports').fetchone()[0],2)

    def test_disabled_analysis_needs_explicit_resume(self):
        self.read_all();row,_=flow.load(self.app,self.c,'owner',self.goal)
        flow.approve(self.app,'owner',dict(action='goal_automation',goal=self.goal,revision=row['revision'],enabled=False,max_actions=5,finish='review'))
        self.assertEqual(reports.tick(self.app),0)
        self.call('goal_report_resume',consent=True);reports.tick(self.app)
        self.assertEqual(self.model_calls,1)

    def test_scope_guard_admits_only_the_current_report_attempt(self):
        self.read_all();checks=[]
        original=self.app.generate
        async def guarded(*a,**kw):
            task_budget.ensure_dispatch()
            with self.app.database() as c:
                self.assertFalse(reports.allowed(self.app,c,'owner','foreign'))
            checks.append(True)
            return await original(*a,**kw)
        self.app.generate=guarded
        with patch.object(task_budget,'enabled',return_value=False):reports.tick(self.app)
        self.assertEqual(checks,[True]);self.assertEqual(self.report()['state'],'ready')

    def test_account_change_during_analysis_blocks_saved_report(self):
        self.read_all();original=self.app.generate
        async def changed(*a,**kw):
            result=await original(*a,**kw)
            self.app.account=lambda c,a:{'enabled':True,'thread':'thread','name':'different'}
            return result
        self.app.generate=changed;reports.tick(self.app)
        self.assertEqual(self.report()['state'],'uncertain')

    def test_report_tool_reads_and_rechecks_revoked_cached_evidence(self):
        from guduu_personal.search import authorized_read_tools
        self.read_all();reports.tick(self.app)
        self.c.execute('INSERT INTO turns VALUES(?,?,?,?,?,?)',('owner','analysis-question','thread','pending',self.now,self.app.seal('owner','analysis-question',{})));self.c.commit()
        reads=authorized_read_tools.Reads(self.app,'owner','analysis-question','thread',{})
        with patch.object(authorized_read_tools.connector_tools,'authorize'),patch.object(authorized_read_tools.task_reports,'authorize'):
            self.assertEqual(reads.investigations({})['items'][0]['state'],'ready')
            payload=reads.investigation({'id':self.report()['id']})
            self.assertEqual(payload['state'],'ready')
            with patch.object(ops,'binding',return_value='revoked'):
                with self.assertRaises(RuntimeError):reads.investigation({'id':self.report()['id']})

    def test_followup_requires_explicit_consent_and_valid_index(self):
        self.read_all();reports.tick(self.app)
        for fields in ({'index':0,'consent':False},{'index':True,'consent':True},{'index':4,'consent':True}):
            with self.subTest(fields=fields),self.assertRaises(self.app.Rejected):self.call('goal_report_accept',**fields)
        self.assertEqual(self.c.execute('SELECT count(*) FROM personal_ideas').fetchone()[0],1)


class InvestigationHTTP(unittest.TestCase):
    def setUp(self):
        import test_sessions
        self.fixture=test_sessions;self.service=test_sessions.service
        test_sessions.Sessions.setUp(self)
        test_sessions.Sessions.state(self)
        self.stack=[]
        for module in (ops.google_connection,ops.dropbox_connection):
            for name,value in (('projection',{'gmail_readable':True,'readable':True}),('binding','fixture-scope')):
                p=patch.object(module,name,return_value=value);p.start();self.addCleanup(p.stop)
        p=patch.object(self.service,'metering_available',return_value=True);p.start();self.addCleanup(p.stop)
        with self.service.database() as c:
            for table in ('personal_ideas','personal_goal_grants','personal_goal_runs','personal_goal_reports'):c.execute('DELETE FROM '+table)
            decision=dict(action='create',id='',revision='',title='Cross-service check',evidence='Check mail and folder',next_step='',completion_criteria='Receive verified summary',steps=[dict(title='Mail',criteria='Read available',owner='ai',depends_on=[],operation=dict(name='gmail.read',arguments={},acceptance='read_ready')),dict(title='Folder',criteria='Metadata available',owner='ai',depends_on=[0],operation=dict(name='dropbox.list',arguments={'path':''},acceptance='read_ready'))])
            self.goal=goal_followup.apply(self.service,c,'one','thread','source','Check mail and folder',decision)
            c.execute('INSERT INTO turns VALUES(?,?,?,?,?,?)',('one','source','thread','succeeded',time.time(),self.service.seal('one','source',{'text':'Check mail and folder','model':'test'})))
        self.calls=0
        async def generate(*a,**kw):
            self.calls+=1
            receipts=json.loads(kw['cooperation_prompt'].split('Receipts:\n')[1])
            return json.dumps(dict(summary='Mail and folder checked within their read scope.',evidence_ids=[r['id'] for r in receipts],followups=[])),{}
        p=patch.object(self.service,'generate',side_effect=generate);p.start();self.addCleanup(p.stop)

    def call(self,body=None,actor='one'):return self.fixture.Sessions.call(self,body,actor)

    def test_real_sqlite_transactions_http_approval_read_and_foreign_scope(self):
        with self.service.database() as c:revision=flow.load(self.service,c,'one',self.goal)[0]['revision']
        response=self.call(dict(action='goal_automation',goal=self.goal,revision=revision,enabled=True,max_actions=5,finish='review',synthesize=True))
        self.assertEqual(response.status_code,200,response.get_json())
        with patch.object(ops,'run',return_value={'status':'ready','items':[]}):
            for _ in range(3):flow.tick(self.service)
        self.assertEqual(reports.tick(self.service),1)
        with self.service.database() as c:event=reports.projection(self.service,c,'one')[0]
        response=self.call(dict(action='goal_report_read',report=event['id'],revision=event['revision']))
        self.assertEqual(response.status_code,200,response.get_json())
        self.assertIn('checked',response.get_json()['goal_report']['summary'])
        self.assertEqual(self.calls,1)
        response=self.call(dict(action='goal_report_read',report=event['id'],revision=event['revision']),actor='two')
        self.assertEqual(response.status_code,404)

    def test_concurrent_workers_claim_analysis_once(self):
        import threading
        with self.service.database() as c:revision=flow.load(self.service,c,'one',self.goal)[0]['revision']
        self.assertEqual(self.call(dict(action='goal_automation',goal=self.goal,revision=revision,enabled=True,max_actions=5,finish='review',synthesize=True)).status_code,200)
        with patch.object(ops,'run',return_value={'status':'ready','items':[]}):
            for _ in range(3):flow.tick(self.service)
        entered=threading.Event();release=threading.Event();original=self.service.generate;errors=[]
        async def blocked(*a,**kw):
            entered.set();release.wait(3);return await original(*a,**kw)
        def run():
            try:reports.tick(self.service)
            except Exception as exc:errors.append(type(exc).__name__)
        with patch.object(self.service,'generate',side_effect=blocked):
            first=threading.Thread(target=run);first.start();self.assertTrue(entered.wait(3))
            second=threading.Thread(target=run);second.start();second.join(3)
            release.set();first.join(3)
        self.assertFalse(first.is_alive());self.assertFalse(second.is_alive());self.assertEqual(errors,[]);self.assertEqual(self.calls,1)


class ParallelInvestigation(Investigation):
    def test_parallel_children_share_attempt_and_persist_results(self):
        import sqlite3,tempfile,threading
        from contextlib import contextmanager
        from pathlib import Path
        self.read_all()
        gr,gd=flow.grant(self.app,self.c,'owner',self.goal)
        gd.pop("max_parallel_analysts", None)  # Legacy parallel grant
        gd.update(parallel_analysis=True,max_analysis_calls=3)
        self.c.execute('UPDATE personal_goal_grants SET document=? WHERE actor=? AND goal=?',(self.app.seal('owner','goal-grant:'+self.goal,gd),'owner',self.goal));self.c.commit()
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/'fixture.sqlite3'
            with sqlite3.connect(path) as dest:self.c.backup(dest)
            @contextmanager
            def database(**kw):
                c=sqlite3.connect(path,timeout=10);c.row_factory=sqlite3.Row
                try:c.execute('BEGIN IMMEDIATE');yield c;c.commit()
                except BaseException:c.rollback();raise
                finally:c.close()
            from guduu_personal.execution import execution_trace
            contexts = []
            self.app.database=database;barrier=threading.Barrier(2);tasks=[];prompts=[]
            async def generate(settings,*args,**kwargs):
                self.assertEqual(settings['_read_tools'],[]);self.assertTrue(settings['_evidence_analysis_only'])
                contexts.append(execution_trace._analysis.get())
                tasks.append(task_budget.task_id('missing'));prompt=kwargs['cooperation_prompt'];prompts.append(prompt)
                receipts=json.JSONDecoder().raw_decode(prompt.split('Receipts:\n')[1])[0]
                if len(receipts)==1:barrier.wait(timeout=3)
                return json.dumps({'summary':'Verified analysis','evidence_ids':[r['id'] for r in receipts],'followups':[]}),{}
            self.app.generate=generate
            self.assertEqual(reports.tick(self.app),1);self.assertEqual(len(tasks),3);self.assertEqual(len(set(tasks)),1)
            self.assertIsNone(execution_trace._analysis.get())
            self.assertEqual({value[4] for value in contexts}, set(tasks))
            self.assertEqual({value[6] for value in contexts}, {0, 1, None})
            self.assertEqual(set(contexts[-1][5]), set(contexts[0][5] + contexts[1][5]))
            with database() as c:
                row=c.execute('SELECT * FROM personal_goal_reports').fetchone()
                data=self.app.unseal('owner','goal-report:'+row['id'],row['document'])
                self.assertEqual(row['state'],'ready');self.assertEqual(len(data['children']),2)
                self.assertTrue(all(v['state']=='verified' for v in data['children'].values()))
                ref = dict(id=row['id'], digest=reports.digest(data['report']))
                self.assertTrue(reports.fresh(self.app, c, 'owner', ref))
                del data['children']['0']
                reports.store(self.app, c, 'owner', row, data, 'ready')
                self.assertFalse(reports.fresh(self.app, c, 'owner', ref))
                self.assertFalse(reports.completion_ready(self.app, c, 'owner', self.goal))
            self.assertEqual(reports.tick(self.app),0);self.assertEqual(len(tasks),3)

    def test_budget_selected_at_approval_reserves_synthesis(self):
        row,_=flow.load(self.app,self.c,'owner',self.goal)
        request=dict(action='goal_automation',goal=self.goal,revision=row['revision'],enabled=True,
                     max_actions=5,finish='review',synthesize=True,parallel_analysis=True)
        for calls,width in ((1,1),(4,4),(22,1),(4,True)):
            with self.subTest(calls=calls,width=width),self.assertRaises(self.app.Rejected):
                flow.approve(self.app,'owner',dict(request,max_analysis_calls=calls,max_parallel_analysts=width))
        result=flow.approve(self.app,'owner',dict(request,max_analysis_calls=5,max_parallel_analysts=1))
        grant=result['goal_automation']['grants'][0]
        self.assertEqual((grant['max_analysis_calls'],grant['max_parallel_analysts']),(5,1))

    def test_four_evidence_groups_execute_in_two_waves_before_synthesis(self):
        import threading
        import sqlite3
        import tempfile
        from pathlib import Path
        from contextlib import contextmanager

        _, record = flow.load(self.app,self.c,'owner',self.goal)
        import uuid
        for original in list(record['goal']['milestones']):
            record['goal']['milestones'].append(dict(original,id=str(uuid.uuid4()),depends_on=[record['goal']['milestones'][-1]['id']]))
        goal_followup.save(self.app,self.c,'owner',record)
        self.c.commit()
        row,_=flow.load(self.app,self.c,'owner',self.goal)
        flow.approve(self.app,'owner',dict(action='goal_automation',goal=self.goal,revision=row['revision'],
                     enabled=True,max_actions=5,finish='review',synthesize=True,parallel_analysis=True,
                     max_analysis_calls=5,max_parallel_analysts=2))
        with patch.object(ops,'run',return_value={'status':'ready','items':[],'partial':False}):
            for index in range(5):
                flow.tick(self.app,self.now+index)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)/'reports.db'
            dest = sqlite3.connect(path)
            try:
                self.c.backup(dest)
            finally:
                dest.close()
            @contextmanager
            def database(**kwargs):
                conn = sqlite3.connect(path)
                conn.row_factory = sqlite3.Row
                try:
                    with conn:
                        conn.execute('BEGIN IMMEDIATE')
                        yield conn
                finally:
                    conn.close()
            self.app.database = database
            calls = []
            barrier = threading.Barrier(2)
            async def generate(settings,*args,**kwargs):
                prompt = kwargs['cooperation_prompt']
                receipts = json.JSONDecoder().raw_decode(prompt.split('Receipts:\n')[1])[0]
                calls.append(len(receipts))
                if len(receipts)==1:
                    barrier.wait(timeout=3)
                return json.dumps(dict(summary='Verified',evidence_ids=[r['id'] for r in receipts],followups=[])),{}
            self.app.generate = generate
            self.assertEqual(reports.tick(self.app),1)
            self.assertEqual(calls,[1,1,1,1,4])
            with database() as conn:
                self.assertEqual(conn.execute('SELECT state FROM personal_goal_reports').fetchone()[0],'ready')
            self.assertEqual(reports.tick(self.app),0)

    def test_parallel_without_analysis_consent_is_rejected(self):
        row,_=flow.load(self.app,self.c,'owner',self.goal)
        with self.assertRaises(Exception):
            flow.approve(self.app,'owner',dict(action='goal_automation',goal=self.goal,revision=row['revision'],enabled=True,max_actions=5,finish='review',parallel_analysis=True))

    def test_parallel_failure_budget_and_revocation_never_summarize_or_retry(self):
        import sqlite3,tempfile,threading
        from contextlib import contextmanager
        from pathlib import Path
        self.read_all()
        _,grant=flow.grant(self.app,self.c,'owner',self.goal)
        grant.update(parallel_analysis=True,max_analysis_calls=3,max_parallel_analysts=2)
        self.c.execute('UPDATE personal_goal_grants SET document=? WHERE actor=? AND goal=?',(self.app.seal('owner','goal-grant:'+self.goal,grant),'owner',self.goal));self.c.commit()
        for mode in ('provider_unknown','budget','revoked'):
            with self.subTest(mode=mode),tempfile.TemporaryDirectory() as directory:
                path=Path(directory)/'fixture.sqlite3'
                with sqlite3.connect(path) as dest:self.c.backup(dest)
                @contextmanager
                def database(**kw):
                    c=sqlite3.connect(path,timeout=10);c.row_factory=sqlite3.Row
                    try:c.execute('BEGIN IMMEDIATE');yield c;c.commit()
                    except BaseException:c.rollback();raise
                    finally:c.close()
                self.app.database=database
                self.app.account=lambda c,a:{'enabled':True,'thread':'thread','name':'GuDuu'}
                barrier=threading.Barrier(2);calls=[]
                async def generate(settings,*args,**kwargs):
                    calls.append(task_budget.task_id('missing'));barrier.wait(timeout=3)
                    if mode=='budget':raise task_budget.BudgetPause({})
                    if mode=='provider_unknown':raise TimeoutError('unknown provider outcome')
                    self.app.account=lambda c,a:{'enabled':True,'thread':'thread','name':'changed'}
                    return '{}',{}
                self.app.generate=generate
                self.assertEqual(reports.tick(self.app),1)
                self.assertEqual(len(calls),2);self.assertEqual(len(set(calls)),1)
                with database() as c:
                    row=c.execute('SELECT * FROM personal_goal_reports').fetchone()
                    self.assertEqual(row['state'],'needs_input' if mode=='budget' else 'uncertain')
                self.assertEqual(reports.tick(self.app),0);self.assertEqual(len(calls),2)


class ChildVerification(unittest.TestCase):
    def test_exact_persisted_groups_required(self):
        from guduu_personal.goals.goal_subagents import verified_children
        receipts = [{"id": x} for x in "ABC"]
        def child(ids):
            return dict(state="verified", evidence_ids=ids,
                        result=dict(summary="Verified findings", evidence_ids=ids))
        data = dict(parallel_analysis=True, max_analysis_calls=3,
                    max_parallel_analysts=2, children={"0": child(["A", "C"]), "1": child(["B"])})
        self.assertTrue(verified_children(data, receipts))
        for wrong in ({}, {"0": child(["A", "C"])},
                      {"0": child(["A", "C"]), "1": child(["A"])},
                      {"0": child(["A", "C"]), "1": dict(child(["B"]), state="uncertain")},
                      {"0": child(["A", "C"]), "1": dict(child(["B"]), result=child(["C"])["result"])}):
            self.assertFalse(verified_children(dict(data, children=wrong), receipts))

    def test_prose_cannot_certify_dispatch(self):
        for prose in ("Evaluated in parallel across two analyst slots.", "已並行執行兩個分析任務"):
            body = json.dumps(dict(summary=prose, evidence_ids=["A"], followups=[]))
            self.assertIsNone(reports.outcome(body, [{"id": "A"}]))
