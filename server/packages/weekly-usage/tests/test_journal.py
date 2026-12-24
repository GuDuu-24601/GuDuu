# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Synthetic accounting checks, prepared for explicitly delegated validation."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from tempfile import TemporaryDirectory
from pathlib import Path
import unittest

from guduu_usage import Journal, UsageError
from guduu_usage.journal import DEFAULT


class JournalCases(unittest.TestCase):
    def setUp(self):
        self.directory=TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.now=datetime(2026,10,25,23,59,tzinfo=timezone.utc).timestamp()
        self.journal=Journal(Path(self.directory.name)/'usage.sqlite3',clock=lambda:self.now)
        self.journal.install()

    def reserve(self, identity='a', scope='personal', owner='alice', units=100):
        self.journal.reserve(scope,owner,identity,'task','dialogue','model',units)

    def test_accounting_status_filter_is_applied_before_pagination(self):
        for index in range(25):
            self.reserve(str(index))
            self.journal.settle('personal','alice',str(index),None)
        for index in range(25,50):self.reserve(str(index))
        self.reserve('other-scope',scope='organization')
        first=self.journal.accounting('personal',status='unknown')
        second=self.journal.accounting('personal',first['next_cursor'],status='unknown')
        self.assertEqual(len(first['records']),20)
        self.assertEqual(len(second['records']),5)
        self.assertTrue(all(row['status']=='unknown' for row in first['records']+second['records']))
        self.assertEqual(len({row['id'] for row in first['records']+second['records']}),25)
        with self.assertRaises(UsageError):self.journal.accounting('personal',status='invalid')

    def test_scope_owner_and_new_week_are_independent(self):
        self.reserve()
        self.assertEqual(self.journal.read('personal','bob')['held_units'],0)
        self.assertEqual(self.journal.read('organization','alice')['held_units'],0)
        self.now+=120
        self.assertEqual(self.journal.read('personal','alice')['held_units'],0)
        self.journal.settle('personal','alice','a',{'prompt_tokens':5,'completion_tokens':5,'total_tokens':10})
        self.assertEqual(self.journal.read('personal','alice')['used_units'],0)
        self.now-=120
        self.assertEqual(self.journal.read('personal','alice')['used_units'],25)

    def test_unknown_is_not_zero_and_cannot_be_released_as_unsent(self):
        self.reserve()
        self.journal.settle('personal','alice','a',None)
        state=self.journal.read('personal','alice')
        self.assertEqual((state['held_units'],state['used_units'],state['unknown_calls']),(100,0,1))
        with self.assertRaises(UsageError):
            self.journal.settle('personal','alice','a',None,not_dispatched=True)
        self.journal.settle('personal','alice','a',{'prompt_tokens':10,'completion_tokens':5,'total_tokens':15})
        state=self.journal.read('personal','alice')
        self.assertEqual((state['held_units'],state['used_units']),(0,30))

    def test_policy_changes_do_not_reprice_reservations(self):
        self.reserve()
        p=dict(DEFAULT,output_weight=9)
        self.journal.configure('personal',p,'initial','123')
        usage={'prompt_tokens':10,'completion_tokens':10,'total_tokens':20}
        self.journal.settle('personal','alice','a',usage)
        self.journal.settle('personal','alice','a',usage)
        self.assertEqual(self.journal.read('personal','alice')['used_units'],50)
        with self.assertRaises(UsageError):
            self.journal.configure('personal',p,'initial','123')
        with self.assertRaises(UsageError):
            self.journal.settle('personal','alice','a',dict(usage,prompt_tokens=11,total_tokens=21))

    def test_concurrent_admission_cannot_overspend(self):
        self.journal.configure('personal',dict(DEFAULT,weekly_units=100,max_reserved_units=100),'initial','123')
        def attempt(identity):
            try:self.reserve(identity,units=60);return True
            except UsageError:return False
        with ThreadPoolExecutor(max_workers=2) as pool:
            results=list(pool.map(attempt,['a','b']))
        self.assertEqual(sum(results),1)
        self.assertEqual(self.journal.read('personal','alice')['held_units'],60)

    def test_cached_tokens_and_overrun_keep_actual_usage(self):
        self.journal.configure('personal',dict(DEFAULT,cached_input_weight=0),'initial','123')
        self.reserve(units=10)
        self.journal.settle('personal','alice','a',{'prompt_tokens':10,'completion_tokens':10,'total_tokens':20,'prompt_tokens_details':{'cached_tokens':5}})
        state=self.journal.read('personal','alice')
        self.assertEqual(state['used_units'],45)
        self.assertEqual(state['calls'][0]['status'],'overrun')
        self.assertEqual(state['reported_tokens']['cached_input_tokens'],5)

    def test_malformed_usage_never_creates_a_charge(self):
        self.reserve()
        self.journal.settle('personal','alice','a',{'prompt_tokens':True,'completion_tokens':2,'total_tokens':3})
        self.assertEqual(self.journal.read('personal','alice')['held_units'],100)
        with self.assertRaises(UsageError):self.reserve()

    def unknown_change(self, action='release_hold', identity='a'):
        self.reserve(identity)
        self.journal.settle('personal','alice',identity,None)
        row=next(r for r in self.journal.accounting('personal')['records'] if r['id']==identity)
        return dict(request_id='a'*32,owner='alice',id=identity,revision=row['revision'],action=action,reason='Supplier receipt unavailable',consent=True)

    def test_release_keeps_unknown_and_audit_is_idempotent(self):
        change=self.unknown_change()
        result=self.journal.reconcile('personal',change,'123')
        self.assertEqual(result['status'],'unknown_released')
        self.assertIsNone(result['actual_units'])
        self.assertIsNone(result['usage'])
        self.assertEqual((result['reserved'],result['held_units']),(100,0))
        self.assertEqual(self.journal.reconcile('personal',change,'123'),result)
        self.assertEqual(len(self.journal.accounting('personal')['records'][0]['history']),1)
        self.assertEqual(self.journal.read('personal','alice')['unknown_calls'],1)
        with self.assertRaises(UsageError):
            self.journal.reconcile('personal',dict(change,request_id='b'*32),'123')

    def test_later_receipt_uses_original_policy_without_double_charge(self):
        change=self.unknown_change()
        result=self.journal.reconcile('personal',change,'123')
        self.journal.configure('personal',dict(DEFAULT,output_weight=9),'initial','123')
        change.update(request_id='b'*32,revision=result['revision'],action='record_usage',usage={'input_tokens':10,'output_tokens':5,'total_tokens':15,'cached_input_tokens':0},evidence_ref='provider:request-123',evidence_sha256='c'*64)
        result=self.journal.reconcile('personal',change,'123')
        self.assertEqual(result['actual_units'],30)
        self.journal.reconcile('personal',change,'123')
        self.assertEqual(self.journal.read('personal','alice')['used_units'],30)
        self.assertEqual(len(self.journal.accounting('personal')['records'][0]['history']),2)

    def test_accounting_cannot_cross_owner_scope_or_change_running_request(self):
        change=self.unknown_change()
        for scope,owner in [('organization','alice'),('personal','bob')]:
            with self.assertRaises(UsageError):self.journal.reconcile(scope,dict(change,owner=owner),'123')
        self.reserve('running')
        row=next(r for r in self.journal.accounting('personal')['records'] if r['id']=='running')
        with self.assertRaises(UsageError):
            self.journal.reconcile('personal',dict(change,id='running',revision=row['revision']),'123')
        self.assertEqual(self.journal.read('personal','alice')['held_units'],200)

    def test_duplicate_or_malformed_receipt_is_rejected(self):
        change=self.unknown_change(action='record_usage')
        change.update(usage={'input_tokens':1,'output_tokens':2,'total_tokens':4},evidence_ref='provider:receipt',evidence_sha256='c'*64)
        with self.assertRaises(UsageError):self.journal.reconcile('personal',change,'123')
        change['usage']['total_tokens']=3
        self.journal.reconcile('personal',change,'123')
        second=self.unknown_change(action='record_usage',identity='second')
        second.update(request_id='b'*32,usage=change['usage'],evidence_ref=change['evidence_ref'],evidence_sha256=change['evidence_sha256'])
        with self.assertRaises(UsageError):self.journal.reconcile('personal',second,'123')
        self.assertEqual(self.journal.read('personal','alice')['held_units'],100)
