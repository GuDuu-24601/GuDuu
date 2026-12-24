# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Isolated account-scoped idea/goal persistence; no live model or billing data."""
import json
import sqlite3
import time
import unittest
import uuid
from contextlib import contextmanager
from types import SimpleNamespace
from guduu_personal.goals import idea_board as board

class Rejected(Exception):
    def __init__(self,code,status=400): self.code,self.status=code,status

class IdeaBoard(unittest.TestCase):
    def setUp(self):
        self.c=sqlite3.connect(':memory:');self.c.row_factory=sqlite3.Row;board.install(self.c);self.c.commit()
        self.actor='owner';self.id=str(uuid.uuid4())
        @contextmanager
        def database(*, readonly=False):
            previous=self.c.execute('PRAGMA query_only').fetchone()[0]
            if readonly:self.c.execute('PRAGMA query_only=ON')
            try:
                with self.c: yield self.c
            finally:
                self.c.execute('PRAGMA query_only='+str(previous))
        def seal(actor,kind,value): return json.dumps([actor,kind,value])
        def unseal(actor,kind,raw):
            a,k,value=json.loads(raw)
            if (a,k)!=(actor,kind): raise ValueError('scope')
            return value
        self.app=SimpleNamespace(database=database,seal=seal,unseal=unseal,Rejected=Rejected,identify=lambda:self.actor)
    def tearDown(self): self.c.close()
    def call(self,mode,revision='',actor='owner',**kw):
        return board.handle(self.app,actor,dict(action='personal_ideas',mode=mode,revision=revision,**kw))
    def create(self,text='An idea',actor='owner'):
        return self.call('create',actor=actor,id=self.id,text=text,created=100)['idea']
    def rows(self,actor='owner'): return self.call('list',actor=actor)['idea_board']['items']
    def test_legacy_create_is_idempotent_and_preserves_date(self):
        first=self.create(); self.assertEqual(first,self.create());self.assertEqual(first['created'],100)
        self.assertEqual(len(self.rows()),1)
        with self.assertRaises(Rejected):self.create('Different text')
    def test_set_aside_restore_and_conflict(self):
        first=self.create(); aside=self.call('stage',first['revision'],id=self.id,stage='aside')['idea']
        self.assertEqual(aside['stage'],'aside');self.assertEqual(self.rows()[0],aside)
        self.assertEqual(self.call('stage',first['revision'],id=self.id,stage='aside')['idea'],aside)
        with self.assertRaises(Rejected) as error:self.call('stage',first['revision'],id=self.id,stage='inbox')
        self.assertEqual(error.exception.status,409)
        restored=self.call('stage',aside['revision'],id=self.id,stage='inbox')['idea'];self.assertEqual(restored['stage'],'inbox')
    def test_conversion_has_one_goal_and_keeps_original(self):
        first=self.create(); result=self.call('convert',first['revision'],id=self.id,title='Plan')['idea']
        self.assertEqual(result['text'],first['text']);self.assertEqual(result['stage'],'converted')
        self.assertEqual(result['goal']['status'],'planned')
        retry=self.call('convert',first['revision'],id=self.id,title='Plan')['idea']
        self.assertEqual(retry,result);self.assertEqual(self.create(),result)
        with self.assertRaises(Rejected):self.call('convert',first['revision'],id=self.id,title='Another')
        with self.assertRaises(Rejected):self.call('stage',result['revision'],id=self.id,stage='aside')
        self.assertEqual(len(self.rows()),1)
    def test_can_convert_set_aside_idea(self):
        first=self.create(); aside=self.call('stage',first['revision'],id=self.id,stage='aside')['idea']
        with self.assertRaises(Rejected):self.call('convert',first['revision'],id=self.id,title='Plan')
        result=self.call('convert',aside['revision'],id=self.id,title='Plan')['idea'];self.assertIsNotNone(result['goal'])
    def test_actor_scope_with_same_id(self):
        self.create();self.actor='other';self.assertEqual(self.rows('other'),[])
        with self.assertRaises(Rejected):self.call('convert',actor='other',id=self.id,title='Steal')
        self.create('Other text','other');self.assertEqual(self.rows('other')[0]['text'],'Other text')
        self.actor='owner';self.assertEqual(self.rows()[0]['text'],'An idea')
    def test_identity_change_rolls_back(self):
        self.actor='other'
        with self.assertRaises(Rejected):self.create()
        self.actor='owner';self.assertEqual(self.rows(),[])
    def test_edit_preserves_identity_and_checks_revision(self):
        first=self.create()
        updated=self.call('edit',first['revision'],id=self.id,text=' Revised text ')['idea']
        self.assertEqual(updated['text'],'Revised text')
        self.assertEqual(updated['created'],first['created'])
        self.assertEqual(updated['stage'],first['stage'])
        with self.assertRaises(Rejected):self.call('edit',first['revision'],id=self.id,text='stale')
        self.assertEqual(self.rows()[0],updated)
    def test_delete_requires_revision_and_actor(self):
        first=self.create()
        with self.assertRaises(Rejected):self.call('delete','stale',id=self.id)
        self.actor='other'
        with self.assertRaises(Rejected):self.call('delete',first['revision'],id=self.id,actor='other')
        self.actor='owner'
        self.assertEqual(self.call('delete',first['revision'],id=self.id),{'deleted_idea':self.id})
        self.assertEqual(self.rows(),[])
    def test_edit_delete_preserve_linked_goal(self):
        first=self.create(); converted=self.call('convert',first['revision'],id=self.id,title='Keep goal')['idea']
        for mode,args in [('edit',{'text':'changed'}),('delete',{})]:
            with self.assertRaises(Rejected):self.call(mode,converted['revision'],id=self.id,**args)
        self.assertEqual(self.rows()[0],converted)
    def test_invalid_edits_and_changed_identity_roll_back(self):
        first=self.create()
        for value in ['', ' '*3, 'x'*4001, '\x00']:
            with self.assertRaises(Rejected):self.call('edit',first['revision'],id=self.id,text=value)
        self.actor='other'
        with self.assertRaises(Rejected):self.call('edit',first['revision'],id=self.id,text='Denied')
        with self.assertRaises(Rejected):self.call('delete',first['revision'],id=self.id)
        self.actor='owner';self.assertEqual(self.rows()[0],first)
    def test_invalid_inputs(self):
        for value in ['', ' '*10, 'x'*4001, '\x00']:
            with self.assertRaises(Rejected):self.create(value)
        for value in [float('nan'),float('inf'),True,-1,time.time()+90000]:
            with self.assertRaises(Rejected):self.call('create',id=self.id,text='A',created=value)
        with self.assertRaises(Rejected):self.call('create',id='foreign',text='A',created=0)
        with self.assertRaises(Rejected):self.call('list',unexpected=True)
    def test_limit_does_not_block_existing_idempotent_create(self):
        first=self.create();previous=board.MAX_IDEAS;board.MAX_IDEAS=1
        try:
            self.assertEqual(self.create(),first)
            with self.assertRaises(Rejected):self.call('create',id=str(uuid.uuid4()),text='New',created=0)
        finally:board.MAX_IDEAS=previous
    def test_finished_connection_checks_do_not_block_new_ideas(self):
        check={'id':str(uuid.uuid4()),'text':'Check mail','created':1,'stage':'converted',
               'goal':{'id':'g','title':'Check new Gmail messages','status':'completed','connection_task':{'service':'gmail'}}}
        self.c.execute('INSERT INTO personal_ideas VALUES(?,?,?,?)',('owner',check['id'],'r',self.app.seal('owner',board.KIND+check['id'],check)))
        previous=board.MAX_IDEAS;board.MAX_IDEAS=1
        try:
            self.create()
            with self.assertRaises(Rejected) as error:self.call('create',id=str(uuid.uuid4()),text='New',created=0)
            self.assertEqual(error.exception.code,'IDEAS_LIMIT')
        finally:board.MAX_IDEAS=previous
    def converted_with_rows(self):
        idea=self.create();goal=self.call('convert',idea['revision'],id=self.id,title='Delete me')['idea']
        for table,columns in [('personal_goal_followups','actor,id,goal,revision,created,document'),('personal_goal_reviews','actor,goal,day,created,document'),
                              ('personal_goal_grants','actor,goal,id,enabled,document'),('personal_goal_runs','actor,id,goal,step,grant_id,state,updated,document')]:
            self.c.execute(f'CREATE TABLE IF NOT EXISTS {table}({columns})')
        self.c.execute("INSERT INTO personal_goal_followups VALUES('owner','f',?,?,1,'{}')",(self.id,goal['revision']))
        self.c.execute("INSERT INTO personal_goal_reviews VALUES('owner',?,'2026-12-01',1,'{}')",(self.id,))
        self.c.execute("INSERT INTO personal_goal_grants VALUES('owner',?,'grant',1,'{}')",(self.id,))
        self.c.execute("INSERT INTO personal_goal_followups VALUES('owner','other','keep','r',1,'{}')")
        self.c.commit()
        return goal
    def test_delete_goal_removes_converted_idea_and_its_follow_up_rows(self):
        goal=self.converted_with_rows()
        with self.assertRaises(Rejected) as error:self.call('delete',goal['revision'],id=self.id)
        self.assertEqual(error.exception.code,'IDEA_ALREADY_CONVERTED')
        with self.assertRaises(Rejected) as error:self.call('delete_goal','stale',id=self.id)
        self.assertEqual(error.exception.code,'CHANGED')
        self.actor='other'
        with self.assertRaises(Rejected):self.call('delete_goal',goal['revision'],id=self.id)
        self.actor='owner';self.assertEqual(len(self.rows()),1)
        self.assertEqual(self.call('delete_goal',goal['revision'],id=self.id),{'deleted_idea':self.id,'deleted_goal':goal['goal']['id']})
        self.assertEqual(self.rows(),[])
        for table in ('personal_goal_reviews','personal_goal_grants'):
            self.assertEqual(self.c.execute(f'SELECT count(*) FROM {table}').fetchone()[0],0)
        self.assertEqual(self.c.execute('SELECT goal FROM personal_goal_followups').fetchall()[0][0],'keep')
        with self.assertRaises(Rejected) as error:self.call('delete_goal',goal['revision'],id=self.id)
        self.assertEqual(error.exception.code,'IDEA_NOT_FOUND')
    def test_delete_goal_waits_for_open_execution(self):
        goal=self.converted_with_rows()
        self.c.execute("INSERT INTO personal_goal_runs VALUES('owner','run',?,'s','grant','dispatching',1,'{}')",(self.id,));self.c.commit()
        with self.assertRaises(Rejected) as error:self.call('delete_goal',goal['revision'],id=self.id)
        self.assertEqual(error.exception.code,'GOAL_EXECUTION_UNCONFIRMED')
        self.assertEqual(len(self.rows()),1)
        self.c.execute("UPDATE personal_goal_runs SET state='failed'");self.c.commit()
        self.call('delete_goal',goal['revision'],id=self.id)
        # Run receipts remain as an audit of what was executed.
        self.assertEqual(self.c.execute('SELECT state FROM personal_goal_runs').fetchone()[0],'failed')
        with self.assertRaises(Rejected):
            idea=self.create();self.call('delete_goal',idea['revision'],id=self.id)
    def test_milestone_lifecycle_retry_and_conflict(self):
        idea=self.create(); goal=self.call('convert',idea['revision'],id=self.id,title='Plan')['idea']
        mid=str(uuid.uuid4())
        def save(revision,title='Step one',completed=False):
            return self.call('milestone',revision,id=self.id,milestone_id=mid,title=title,completed=completed)['idea']
        first=save(goal['revision']);self.assertEqual(save(goal['revision']),first)
        done=save(first['revision'],completed=True)
        self.assertTrue(done['goal']['milestones'][0]['completed'])
        with self.assertRaises(Rejected):save(first['revision'],title='Stale edit')
        edited=save(done['revision'],title='Revised step',completed=True)
        undone=save(edited['revision'],title='Revised step')
        self.assertFalse(undone['goal']['milestones'][0]['completed'])
        self.assertEqual(len(undone['goal']['milestones']),1)
        self.assertEqual(self.rows()[0],undone)
        self.assertEqual(undone['goal']['id'],goal['goal']['id'])
        self.assertEqual(undone['text'],idea['text'])
    def test_milestone_isolation_and_validation(self):
        idea=self.create();mid=str(uuid.uuid4())
        fields=dict(id=self.id,milestone_id=mid,title='Step',completed=False)
        with self.assertRaises(Rejected):self.call('milestone',idea['revision'],**fields)
        goal=self.call('convert',idea['revision'],id=self.id,title='Plan')['idea']
        for patch in [dict(completed=1),dict(completed=True),dict(title=' '),dict(title='x'*161),dict(milestone_id='bad')]:
            with self.assertRaises(Rejected):self.call('milestone',goal['revision'],**(fields|patch))
        self.actor='other'
        with self.assertRaises(Rejected):self.call('milestone',goal['revision'],actor='other',**fields)
        self.actor='owner';self.assertEqual(self.rows()[0],goal)
    def test_milestone_limit(self):
        idea=self.create();goal=self.call('convert',idea['revision'],id=self.id,title='Plan')['idea']
        for n in range(50):
            goal=self.call('milestone',goal['revision'],id=self.id,milestone_id=str(uuid.uuid4()),title=str(n),completed=False)['idea']
        with self.assertRaises(Rejected):self.call('milestone',goal['revision'],id=self.id,milestone_id=str(uuid.uuid4()),title='Extra',completed=False)
        self.assertEqual(len(self.rows()[0]['goal']['milestones']),50)
    def test_empty_list_is_read_only(self):
        self.assertEqual(self.rows(),[]);self.assertEqual(self.c.execute('SELECT count(*) FROM personal_ideas').fetchone()[0],0)

if __name__=='__main__':unittest.main()
