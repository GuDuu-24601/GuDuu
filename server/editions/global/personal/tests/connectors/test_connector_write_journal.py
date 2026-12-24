# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""No-network fixtures for durable external-write boundaries."""
import copy
import json
import sqlite3
import unittest
from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import Mock, patch
from guduu_personal.connectors import connector_write_journal as journal

class Rejected(Exception):
    def __init__(self,code,status=400):self.code,self.status=code,status

class Journal(unittest.TestCase):
    def setUp(self):
        self.c=sqlite3.connect(':memory:');self.c.row_factory=sqlite3.Row;journal.install(self.c)
        self.actor='one';self.connection='binding';self.ident='a'*32
        @contextmanager
        def database():
            with self.c:yield self.c
        self.app=SimpleNamespace(database=database,identify=lambda:self.actor,Rejected=Rejected,
                                 account=lambda c,actor:{'binding':self.connection},
                                 seal=lambda actor,kind,data:json.dumps([actor,kind,data]),unseal=self.unseal)
        self.adapter=SimpleNamespace(validate=lambda v:copy.deepcopy(v),binding=lambda a:a['binding'],
             preflight=Mock(side_effect=lambda *args:({'target':'Known channel'},self.connection)),
             dispatch=Mock(return_value={'id':'remote'}),readback=Mock(return_value={'id':'remote','verified':True}))
        self.addCleanup(self.c.close)
    def unseal(self,actor,kind,value):
        saved_actor,saved_kind,data=json.loads(value)
        if (actor,kind)!=(saved_actor,saved_kind):raise ValueError('scope')
        return data
    def prepare(self):return journal.prepare(self.app,'one',self.ident,'fixture.message',{'text':'Exact content'},self.adapter)
    def confirm(self,p):return journal.confirm(self.app,'one',self.ident,p['digest'],True,self.adapter)
    def test_confirm_then_readback_and_repeat_dispatches_once(self):
        p=self.prepare();self.assertEqual(p['state'],'prepared');self.adapter.dispatch.assert_not_called()
        result=self.confirm(p);self.assertEqual(result['state'],'verified')
        self.assertEqual(self.confirm(p)['state'],'verified');self.assertEqual(self.adapter.dispatch.call_count,1)
        self.assertEqual(result['receipt']['id'],'remote')
    def test_foreign_actor_cannot_load_or_confirm(self):
        p=self.prepare();self.actor='two'
        with self.assertRaises(Rejected):journal.status(self.app,'two',self.ident)
        with self.assertRaises(Rejected):self.confirm(p)
        self.adapter.dispatch.assert_not_called()
    def test_same_id_different_content_cannot_replace_preview(self):
        p=self.prepare()
        with self.assertRaises(Rejected):journal.prepare(self.app,'one',self.ident,'fixture.message',{'text':'Changed'},self.adapter)
        self.assertEqual(journal.status(self.app,'one',self.ident)['digest'],p['digest'])
    def test_false_consent_and_wrong_digest_do_not_dispatch(self):
        p=self.prepare()
        for consent,digest in [(False,p['digest']),(1,p['digest']),(True,'wrong')]:
            with self.assertRaises(Rejected):journal.confirm(self.app,'one',self.ident,digest,consent,self.adapter)
        self.adapter.dispatch.assert_not_called()
    def test_expired_preview_requires_new_review(self):
        p=self.prepare()
        with patch.object(journal.time,'time',return_value=p['expires']+1):
            with self.assertRaises(Rejected):self.confirm(p)
        self.adapter.dispatch.assert_not_called()
    def test_changed_connection_or_target_rejects(self):
        p=self.prepare();self.connection='new'
        with self.assertRaises(Rejected):self.confirm(p)
        self.connection='binding';self.adapter.preflight.side_effect=lambda *args:({'target':'Different'},self.connection)
        with self.assertRaises(Rejected):self.confirm(p)
        self.adapter.dispatch.assert_not_called()
    def test_lost_write_response_is_unknown_and_never_repeated(self):
        p=self.prepare();self.adapter.dispatch.side_effect=TimeoutError()
        self.assertEqual(self.confirm(p)['state'],'uncertain')
        self.assertEqual(self.confirm(p)['state'],'uncertain')
        self.assertEqual(self.adapter.dispatch.call_count,1)
        result=journal.recover(self.app,'one',self.ident,self.adapter)
        self.assertEqual(result['state'],'verified');self.assertEqual(self.adapter.dispatch.call_count,1)
    def test_failure_before_provider_write_is_failed_not_uncertain(self):
        p=self.prepare()
        def dispatch(*args):
            with journal.before_write():raise Rejected('WRITE_CONNECTION_CHANGED',409)
        self.adapter.dispatch.side_effect=dispatch
        result=self.confirm(p)
        self.assertEqual((result['state'],result['failure'],result['can_recover']),('failed','WRITE_CONNECTION_CHANGED',False))
        self.assertEqual(self.confirm(p)['state'],'failed');self.assertEqual(self.adapter.dispatch.call_count,1)
        self.assertEqual(journal.recover(self.app,'one',self.ident,self.adapter)['state'],'failed')
        self.adapter.readback.assert_not_called()
    def test_failure_after_write_started_stays_uncertain(self):
        p=self.prepare()
        def dispatch(*args):
            with journal.before_write():pass
            raise TimeoutError()
        self.adapter.dispatch.side_effect=dispatch
        self.assertEqual(self.confirm(p)['state'],'uncertain')
    def test_missing_or_failed_readback_never_means_write_failed_or_resend(self):
        p=self.prepare();self.adapter.readback.return_value=None
        self.assertEqual(self.confirm(p)['state'],'uncertain')
        self.adapter.readback.side_effect=TimeoutError()
        self.assertEqual(journal.recover(self.app,'one',self.ident,self.adapter)['state'],'uncertain')
        self.assertEqual(self.confirm(p)['state'],'uncertain');self.assertEqual(self.adapter.dispatch.call_count,1)
    def test_crash_after_claim_is_recoverable_by_read_only(self):
        p=self.prepare()
        with self.app.database() as c:
            row,data=journal.load(self.app,c,'one',self.ident)
            journal.save(self.app,c,'one',self.ident,'dispatching',data,'owner_confirmed')
        self.assertEqual(journal.recover(self.app,'one',self.ident,self.adapter)['state'],'dispatching')
        self.adapter.readback.assert_not_called()
        with patch.object(journal.time,'time',return_value=p['expires']+1):
            self.assertEqual(journal.recover(self.app,'one',self.ident,self.adapter)['state'],'verified')
        self.adapter.dispatch.assert_not_called()
    def test_cancel_before_dispatch_and_idempotence(self):
        p=self.prepare()
        self.assertEqual(journal.cancel(self.app,'one',self.ident,p['digest'])['state'],'cancelled')
        self.assertEqual(journal.cancel(self.app,'one',self.ident,p['digest'])['state'],'cancelled')
        self.assertEqual(self.confirm(p)['state'],'cancelled');self.adapter.dispatch.assert_not_called()
    def test_cancel_cannot_claim_remote_undo_after_dispatch(self):
        p=self.prepare();self.confirm(p)
        with self.assertRaises(Rejected):journal.cancel(self.app,'one',self.ident,p['digest'])
    def test_reentrant_confirmation_cannot_double_send(self):
        p=self.prepare();nested=[]
        def dispatch(*args):nested.append(self.confirm(p));return {'id':'remote'}
        self.adapter.dispatch.side_effect=dispatch
        self.assertEqual(self.confirm(p)['state'],'verified')
        self.assertEqual(nested[0]['state'],'dispatching');self.assertEqual(self.adapter.dispatch.call_count,1)
    def test_revocation_during_readback_does_not_mark_verified(self):
        p=self.prepare()
        def changed(*args):self.connection='revoked';return {'id':'remote'}
        self.adapter.readback.side_effect=changed
        with self.assertRaises(Rejected):self.confirm(p)
        self.assertNotEqual(journal.status(self.app,'one',self.ident)['state'],'verified')
