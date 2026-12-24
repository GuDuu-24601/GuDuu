# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""P0-08, confirmed memory only. Synthetic data and a controlled seven-day clock."""
import sqlite3
import time
import unittest
from unittest.mock import patch

from guduu_personal.memory import history_recall
from guduu_personal.memory import memory
from guduu_personal.memory import memory_views
from guduu_personal.catalog import personal_tools
from test_sessions import Sessions, service


class Profiles(unittest.TestCase):
    call, state, setUp = Sessions.call, Sessions.state, Sessions.setUp

    def save(self, state, id, content, profile=None, **extra):
        return self.call(dict(action='memory_save', revision=state['revision'], id=id,
                              enabled=True, content=content, profile=profile, **extra))

    def test_owner_projection_review_and_legacy_edit(self):
        profile = dict(kind='person', name='Reed', field='Office')
        one = self.save(self.state(), 'a'*32, 'East wing', profile).get_json()
        two = self.save(one, 'b'*32, 'West tower', profile, expires_at=time.time()+86400).get_json()
        overview = two['memory_overview']
        self.assertEqual(overview['profiles'][0]['ids'], ['a'*32, 'b'*32])
        self.assertEqual({row['reason'] for row in overview['review']}, {'expiring', 'possible_conflict'})
        self.assertEqual(self.state('two')['memory_overview']['profiles'], [])
        self.assertEqual(self.state('two')['memory_overview']['review'], [])
        self.assertEqual(self.save(one, 'b'*32, 'stale edit', profile).status_code,409)
        # Old clients omit the field when editing.
        revised = self.call(dict(action='memory_save', revision=two['revision'], id='a'*32,
                                 enabled=True, content='New address')).get_json()
        self.assertEqual(revised['memories'][0]['profile'], profile)
        cleared = self.save(revised, 'a'*32, 'New address').get_json()
        self.assertNotIn('profile', cleared['memories'][0])
        self.assertEqual(cleared['memory_overview']['profiles'][0]['ids'], ['b'*32])

    def test_profile_validation_and_read_time_expiry(self):
        state = self.state()
        for bad in [{'kind':'room','name':'A','field':'B'}, {'kind':'person','name':' ','field':'B'},
                    {'kind':'person','name':'A','field':'B','actor':'two'}]:
            self.assertNotEqual(self.save(state, 'c'*32, 'Private', bad).status_code,200)
        self.assertEqual(self.state()['revision'],state['revision'])
        profile = dict(kind='group', name='Alpine Club', field='meeting')
        now = time.time()
        record = self.save(state,'c'*32,'Tuesday',profile,expires_at=now+60).get_json()['memories'][0]
        self.assertEqual(memory_views.profile_overview([record], now+60),
                         {'profiles':[], 'review':[{'reason':'expired', 'ids':['c'*32]}]})
        account = {'memories':[record], 'room_memories':{}}
        self.assertEqual(memory_views.room_account(account,'room','members')['memories'],[])
        with patch('time.time', return_value=now+61):
            tools = {t.name:t for t in personal_tools.build(personal_tools.snapshot(account,False))}
            self.assertNotIn('memory_search',tools)
            self.assertEqual(tools['memory_health'].handler({})['expired'],1)

    def test_named_profile_uses_current_owner_sources_and_separates_group_names(self):
        rows = [{'id':'p','profile':{'kind':'person','name':'Delta','field':'work'},'content':'Studio','updated':1,'origin':{'kind':'conversation','turn':'t'}},
                {'id':'g','profile':{'kind':'group','name':'Delta','field':'project'},'content':'Atlas','updated':2}]
        tools = {t.name:t for t in personal_tools.build({'memories':rows, 'history':[{'role':'user','content':'irrelevant'}]})}
        answer = tools['memory_profile'].handler({'kind':'person','name':' DELTA '})
        self.assertEqual(answer['entries'],[rows[0]])
        self.assertFalse(answer['partial'])
        self.assertEqual(tools['memory_profile'].handler({'kind':'group','name':'delta'})['entries'],[rows[1]])
        self.assertNotIn('memory_profile',{t.name for t in personal_tools.build({'memories':[]})})

    def test_profile_reassignment_retires_old_history_authorization(self):
        account = {}
        body = dict(id='b'*32, enabled=True, content='Brings tea',
                    profile=dict(kind='person', name='Mina', field='Preference'))
        memory.mutate(account,'memory_save',body)
        token = history_recall.privacy_token(account)
        account['history_recall'] = dict(enabled=True, privacy_token=token)
        memory.mutate(account,'memory_save',{**body, 'profile':{**body['profile'],'name':'Lian'}})
        self.assertTrue(history_recall.settings(account)['requires_review'])
        profiles = memory_views.profile_overview(account['memories'])['profiles']
        self.assertEqual([r['name'] for r in profiles], ['Lian'])

    def test_legacy_named_fields_and_interaction_history(self):
        records = [dict(id='a',enabled=True,content='偏好飲品：茶'),dict(id='b',enabled=True,content='偏好飲品: 咖啡'),
                   dict(id='c',enabled=False,content='偏好飲品: 果汁')]
        for i,content in enumerate(('Met on Tuesday','Called on Friday')):
            records.append(dict(id='meet-'+str(i),enabled=True,content=content,
                                profile=dict(kind='person',name='Ann',field='interaction')))
        overview = memory_views.profile_overview(records)
        self.assertEqual(overview['review'],[{'reason':'possible_conflict','ids':['a','b']}])
        self.assertEqual(overview['profiles'][0]['ids'], ['meet-0','meet-1'])

    def test_daily_health_does_not_mutate_confirmed_entries(self):
        actor = 'profile-schedule'
        state = self.state(actor)
        body = dict(action='memory_save', revision=state['revision'], id='e'*32,
                    content='Thursday', enabled=True, expires_at=time.time()+3600)
        current = self.call(body, actor=actor).get_json()
        now = time.time()
        memory_views.check_due(service,now)
        self.assertEqual(memory_views.check_due(service,now+1),0)
        state = self.state(actor)
        self.assertEqual(state['memory_overview']['checked_at'],now)
        self.assertEqual(state['revision'],current['revision'])
        with service.database() as c:
            stored = c.execute('SELECT document FROM personal_memory_check WHERE actor=?',(actor,)).fetchone()[0]
            self.assertEqual(service.unseal(actor,'memory_check',stored)['expiring'],1)
        memory_views.check_due(service,now+86400)
        self.assertEqual(self.state(actor)['memory_overview']['checked_at'],now+86400)

    def test_seven_day_top_one_and_corrected_sources(self):
        self.check_seven_day_sources(['Alder','Birch','Cedar','Dahlia','Elm','Fir','Ginkgo','Hazel','Iris','Juniper'])

    def test_seven_day_queries_with_twenty_entry_capacity(self):
        # Exercise all 30 questions within the older per-owner capacity.
        for names in (['Alder','Birch','Cedar','Dahlia','Elm'], ['Fir','Ginkgo','Hazel','Iris','Juniper']):
            with self.subTest(names=names):
                self.check_seven_day_sources(names)

    def check_seven_day_sources(self, names):
        account = {}
        topics = [('preference','drink','tea'),('person','mentor','mentor'),('commitment','delivery','parcel')]
        questions = []
        start = 1700000000
        with patch('time.time',return_value=start):
            for n,name in enumerate(names):
                for t,(category,field,object_name) in enumerate(topics):
                    id = f'{3*n+t:032x}'
                    profile = dict(kind='person' if t < 2 else 'group',name=name,field=field)
                    body = dict(id=id, enabled=True, profile=profile, content=f'{object_name} marker {3*n+t:03d}',keep_both=True)
                    memory.mutate(account,'memory_save',body,source='chat',turn=id)
                    question = (f'Which drink does {name} prefer?',
                                f'Who is the mentor for {name}?',
                                f'What delivery is still due for {name}?')[t]
                    questions.append((question,id,body['content']))
            record = account['memories'][0]
            old = record['content']
            body = dict(id=record['id'],content='replacement beverage',enabled=True,keep_both=True)
            memory.mutate(account,'memory_save',body,source='chat',turn='f'*32)
            questions[0] = (questions[0][0], record['id'], body['content'])
        db = sqlite3.connect(':memory:')
        self.addCleanup(db.close)
        db.execute('CREATE TABLE turns(actor,id,thread,status)')
        db.execute('CREATE TABLE deleted_conversations(actor,id)')
        for record_id, source in [(r['id'],r['source_turn']) for r in account['memories']]:
            db.execute("INSERT INTO turns VALUES('one',?,?,'succeeded')", (source,'original-'+record_id))
            db.execute("INSERT INTO turns VALUES('two',?,'other-account','succeeded')", (source,))
        with patch('time.time',return_value=start+7*86400):
            for query,id,content in questions:
                with self.subTest(query=query):
                    hits = memory.retrieve(account,query)
                    self.assertEqual((hits[0]['id'],hits[0]['content']), (id,content))
                    data = personal_tools.snapshot(account,False)
                    first = personal_tools.search(data['memories'], query)[0]
                    self.assertEqual((first['id'],first['content']), (id,content))
                    reference = memory_views.attach_origins(db,'one',account,[first],natural=False)[0]['origin']
                    self.assertEqual(reference,{'kind':'conversation','thread':'original-'+id,
                                                'turn':'f'*32 if id=='0'*32 else id})
                    self.assertFalse(any(row['content']==old for row in hits))
        self.assertEqual(memory_views.explicit_source_turn(record),'f'*32)
