# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Real SQLite and HTTP contracts; external sending is fixture-only."""
import time
import threading
import unittest
from unittest.mock import patch
import test_gmail_outbox as fixture
from guduu_personal.connectors import gmail_outbox as mail
from guduu_personal.connectors import scheduled_writes as schedule
from guduu_personal.connectors import google_connection as google

class ScheduledWrites(unittest.TestCase):
    def setUp(self):
        fixture.Outbox.setUp(self)
        with self.service.database() as c:c.execute('DELETE FROM personal_scheduled_writes')
        self.at=time.time()+120
        self.request={**self.body,'action':'gmail_schedule','send_at':self.at,'timezone':'America/Los_Angeles','recipient_review':mail.recipients(self.draft),'attachment_review':[]}
    call=fixture.Outbox.call
    def draft_value(self):
        with self.service.database() as c:return mail.load(self.service,c,'one',self.body)[1]
    def cancel(self):
        b={k:v for k,v in self.request.items() if k not in ('send_at','timezone','recipient_review','attachment_review')}
        return self.call(dict(b,action='gmail_schedule_cancel',schedule_revision=self.draft_value()['schedule']['revision']))
    def tick(self):return schedule.tick(self.service,self.at+1)
    def test_schedule_waits_then_dispatches_once_after_restart(self):
        with patch.object(mail,'dispatch',return_value='abc123') as send:
            self.assertEqual(self.call(self.request).status_code,200)
            self.assertEqual(self.call(self.request).status_code,200)
            self.assertEqual(schedule.tick(self.service),0);send.assert_not_called()
            self.assertEqual(self.tick(),1);self.assertEqual(self.tick(),0)
            self.assertEqual(send.call_count,1);self.assertEqual(self.draft_value()['state'],'sent')
            self.assertEqual(self.call().json['email_draft']['state'],'sent');self.assertEqual(send.call_count,1)
    def test_cancel_before_due_is_idempotent(self):
        self.call(self.request)
        self.assertEqual(self.cancel().json['email_draft']['state'],'cancelled')
        self.assertEqual(self.cancel().status_code,200)
        with patch.object(mail,'dispatch') as send:self.tick();send.assert_not_called()
    def test_cancel_during_token_refresh_wins(self):
        self.call(self.request)
        def access(*args):self.assertEqual(self.cancel().status_code,200);return 'fixture','g'
        with patch.object(google,'access',side_effect=access),patch.object(mail,'dispatch') as send:self.tick();send.assert_not_called()
        self.assertEqual(self.draft_value()['state'],'cancelled')
    def test_cancel_after_dispatch_claim_cannot_claim_success(self):
        self.call(self.request)
        def send(*args):self.assertEqual(self.cancel().status_code,409);return 'abc123'
        with patch.object(mail,'dispatch',side_effect=send) as dispatch:self.tick();self.tick();self.assertEqual(dispatch.call_count,1)
    def test_unknown_result_never_replays(self):
        self.call(self.request)
        with patch.object(mail,'dispatch',side_effect=TimeoutError()) as send:
            self.tick();schedule.tick(self.service,self.at+1000);self.call(self.request);self.assertEqual(send.call_count,1)
        self.assertEqual(self.draft_value()['state'],'uncertain')
    def test_revoked_permission_blocks(self):
        self.call(self.request)
        with self.service.database() as c:
            a=self.service.account(c,'one');a['google_connection']['generation']='changed';self.service.save(c,'one',a)
        with patch.object(mail,'dispatch') as send:self.tick();send.assert_not_called()
        self.assertEqual(self.draft_value()['state'],'blocked')
    def test_disabled_account_blocks(self):
        self.call(self.request)
        with self.service.database() as c:
            a=self.service.account(c,'one');a['enabled']=False;self.service.save(c,'one',a)
        with patch.object(mail,'dispatch') as send:self.tick();send.assert_not_called()
        self.assertEqual(self.draft_value()['state'],'blocked')
    def test_overdue_schedule_does_not_send_late(self):
        self.call(self.request)
        with patch.object(mail,'dispatch') as send:schedule.tick(self.service,self.at+1000);send.assert_not_called()
        self.assertEqual(self.draft_value()['schedule']['reason'],'schedule_expired')
    def test_revoked_during_token_refresh_blocks(self):
        self.call(self.request)
        def access(*args):
            with self.service.database() as c:
                a=self.service.account(c,'one');a['google_connection']['generation']='changed';self.service.save(c,'one',a)
            return 'fixture','g'
        with patch.object(google,'access',side_effect=access),patch.object(mail,'dispatch') as send:self.tick();send.assert_not_called()
        self.assertEqual(self.draft_value()['state'],'blocked')
    def test_transient_token_failure_retries_later_within_window(self):
        self.call(self.request)
        for code in ('GOOGLE_REFRESH_BUSY','GOOGLE_UNAVAILABLE'):
            with patch.object(google,'access',side_effect=google.Unavailable(code)),patch.object(mail,'dispatch') as send:
                schedule.tick(self.service,self.at+1);send.assert_not_called()
            self.assertEqual(self.draft_value()['state'],'preparing')
            self.assertEqual(self.draft_value()['schedule']['reason'],'authorization_retry')
            with self.service.database() as c:
                c.execute('UPDATE personal_scheduled_writes SET updated=updated-301')
        with patch.object(google,'access',return_value=('fixture','g')),patch.object(mail,'dispatch',return_value='abc123') as send:
            schedule.tick(self.service,self.at+1)
        self.assertEqual(send.call_count,1)
        self.assertEqual(self.draft_value()['state'],'sent')
    def test_rejected_grant_blocks_scheduled_send(self):
        self.call(self.request)
        def reject(*args):
            with self.service.database() as c:
                a=self.service.account(c,'one');a['google_connection']['reauth']=True;self.service.save(c,'one',a)
            raise google.Unavailable('GOOGLE_AUTH_REJECTED')
        with patch.object(google,'access',side_effect=reject),patch.object(mail,'dispatch') as send:self.tick();send.assert_not_called()
        self.assertEqual(self.draft_value()['state'],'blocked')
        self.assertEqual(self.draft_value()['schedule']['reason'],'authorization_unavailable')
    def test_transient_token_failure_after_window_expires(self):
        self.call(self.request)
        with patch.object(google,'access',side_effect=google.Unavailable('GOOGLE_UNAVAILABLE')):schedule.tick(self.service,self.at+1)
        with self.service.database() as c:c.execute('UPDATE personal_scheduled_writes SET updated=updated-301')
        with patch.object(google,'access') as access,patch.object(mail,'dispatch') as send:
            schedule.tick(self.service,max(self.at+1000,time.time()+1));access.assert_not_called();send.assert_not_called()
        self.assertEqual(self.draft_value()['schedule']['reason'],'schedule_expired')
    def test_restart_preparation_can_resume(self):
        self.call(self.request)
        with self.service.database() as c:
            doc,draft=mail.load(self.service,c,'one',self.body);schedule.record(self.service,c,'one',self.body,doc,draft,'preparing','fixture',self.at-400)
        with patch.object(mail,'dispatch',return_value='abc123') as send:self.tick();self.assertEqual(send.call_count,1)
    def test_restart_dispatching_never_repeats(self):
        self.call(self.request)
        with self.service.database() as c:
            doc,draft=mail.load(self.service,c,'one',self.body);schedule.record(self.service,c,'one',self.body,doc,draft,'dispatching','fixture',self.at-400)
        with patch.object(mail,'dispatch') as send:self.tick();send.assert_not_called()
        self.assertEqual(self.draft_value()['state'],'uncertain')
    def test_exact_consent_and_time_and_actor_validation(self):
        for fields in ({'consent':False},{'recipient_review':{}},{'attachment_review':[{}]},{'send_at':0},{'send_at':True},{'send_at':float('nan')},{'send_at':time.time()+40*86400},{'timezone':'Invalid/Zone'},{'connection_binding':'other'}):
            self.assertNotEqual(self.call({**self.request,**fields}).status_code,200)
        self.assertEqual(self.call(self.request,actor='two').status_code,404)
    def test_deleted_source_does_not_send_or_project(self):
        self.call(self.request)
        with self.service.database() as c:c.execute('INSERT INTO deleted_conversations VALUES(?,?,?)',('one',self.thread,time.time()))
        with patch.object(mail,'dispatch') as send:self.tick();send.assert_not_called()
        with self.service.database() as c:self.assertEqual(schedule.projection(self.service,c,'one')['items'],[])
    def test_attachment_disappears_before_due(self):
        self.call(self.request)
        with patch.object(schedule.gmail_attachments,'load',side_effect=ValueError('missing')),patch.object(mail,'dispatch') as send:self.tick();send.assert_not_called()
        self.assertEqual(self.draft_value()['state'],'blocked')
    def test_burst_of_due_items_is_sent_in_one_cycle_once_each(self):
        requests=[self.request]
        for n in range(3):
            ident=str(n)*32
            with self.service.database() as c:
                c.execute('INSERT INTO turns VALUES(?,?,?,?,?,?)',('one',ident,self.thread,'succeeded',time.time(),self.service.seal('one',ident,{'text':'Draft email','reply':'Review','model':'fixture','email_draft':dict(self.draft)})))
            requests.append({**self.request,'id':ident})
        for request in requests:self.assertEqual(self.call(request).status_code,200)
        with patch.object(mail,'dispatch',return_value='abc123') as send:
            self.assertEqual(self.tick(),4);self.assertEqual(send.call_count,4)
            self.assertEqual(self.tick(),0);self.assertEqual(send.call_count,4)
        with self.service.database() as c:
            self.assertEqual({r[0] for r in c.execute('SELECT state FROM personal_scheduled_writes')},{'sent'})
    def test_cycle_is_bounded(self):
        with patch.object(schedule,'send_next',return_value=1) as step:
            self.assertEqual(schedule.tick(self.service,self.at+1),schedule.MAX_SENDS_PER_TICK)
            self.assertEqual(step.call_count,schedule.MAX_SENDS_PER_TICK)
    def test_concurrent_workers_send_once(self):
        self.call(self.request);entered=threading.Event();release=threading.Event()
        def send(*args):entered.set();release.wait(5);return 'abc123'
        with patch.object(mail,'dispatch',side_effect=send) as dispatch:
            first=threading.Thread(target=self.tick);first.start();self.assertTrue(entered.wait(3));self.tick();release.set();first.join(5);self.assertEqual(dispatch.call_count,1)
    def test_readback_does_not_send_and_updates_journal(self):
        self.call(self.request)
        check={k:v for k,v in self.body.items() if k!='consent'};check['action']='gmail_check'
        self.assertEqual(self.call(check).status_code,409)
        with patch.object(mail,'dispatch',side_effect=TimeoutError()):self.tick()
        with patch.object(mail,'readback',return_value='abc123'),patch.object(mail,'dispatch') as send:
            self.assertEqual(self.call(check).json['email_draft']['state'],'sent');send.assert_not_called()
        with self.service.database() as c:self.assertEqual(schedule.projection(self.service,c,'one')['items'][0]['state'],'sent')
    def test_reschedule_requires_new_confirmation_old_cancel_rejected(self):
        self.call(self.request);old=self.draft_value()['schedule']['revision'];self.cancel()
        self.assertEqual(self.call({**self.request,'send_at':self.at+60}).status_code,200)
        self.assertEqual(self.call({**self.body,'action':'gmail_schedule_cancel','schedule_revision':old}).status_code,409)
        self.assertEqual(self.draft_value()['state'],'scheduled')

    def test_schedule_snapshot_invalidates_after_cancellation(self):
        from guduu_personal.search import authorized_read_tools as reads
        self.call(self.request)
        with self.service.database() as c:
            snapshot=schedule.projection(self.service,c,'one')
            self.assertEqual(len(snapshot['items']),1)
            self.assertEqual(schedule.projection(self.service,c,'other')['items'],[])
            self.assertTrue(reads.fresh(self.service,c,'one',self.service.account(c,'one'),{'s':{'scheduled_write_snapshot':snapshot}}))
        self.cancel()
        with self.service.database() as c:
            self.assertFalse(reads.fresh(self.service,c,'one',self.service.account(c,'one'),{'s':{'scheduled_write_snapshot':snapshot}}))

    def test_release_startup_fences_future_schedule_before_any_worker_tick(self):
        from guduu_personal.catalog import launch_policy
        self.assertEqual(self.call(self.request).status_code, 200)
        with launch_policy.using('personal-v1'):
            self.service.install()
            self.service.install()
        draft = self.draft_value()
        self.assertEqual((draft['state'], draft['schedule']['reason']), ('blocked', 'release_confirmation_required'))
        self.assertEqual(sum(h['reason'] == 'release_confirmation_required' for h in draft['schedule']['history']), 1)
        with patch.object(mail, 'dispatch') as send:
            self.tick()
            self.assertEqual(self.call(self.request).status_code, 409)
            send.assert_not_called()
        self.assertEqual(self.cancel().status_code, 200)
        self.assertEqual(self.call(self.request).status_code, 200)
        with patch.object(mail, 'dispatch', return_value='abc123') as send:
            self.tick()
            self.assertEqual(send.call_count, 1)

    def test_release_tick_fences_in_window_and_preserves_uncertain_dispatch(self):
        from guduu_personal.catalog import launch_policy
        for status in ('scheduled', 'preparing', 'dispatching', 'uncertain', 'sent'):
            with self.subTest(status=status):
                with self.service.database() as c:
                    c.execute('DELETE FROM personal_scheduled_writes')
                    doc, draft = mail.load(self.service,c,'one',self.body)
                    draft['state'] = 'draft'
                    mail.save(self.service,c,'one',self.body,doc)
                self.assertEqual(self.call(self.request).status_code, 200)
                with self.service.database() as c:
                    doc, draft = mail.load(self.service,c,'one',self.body)
                    schedule.record(self.service,c,'one',self.body,doc,draft,status,'fixture')
                with launch_policy.using('personal-v1'), patch.object(mail,'dispatch') as send:
                    self.assertEqual(schedule.tick(self.service,self.at+1), 0)
                    send.assert_not_called()
                expected = 'blocked' if status in ('scheduled','preparing') else status
                self.assertEqual(self.draft_value()['state'], expected)
                with patch.object(mail,'dispatch') as send:
                    schedule.tick(self.service,self.at+2)
                    send.assert_not_called()

    def test_release_suspension_during_token_preflight_prevents_send(self):
        from guduu_personal.catalog import launch_policy
        self.assertEqual(self.call(self.request).status_code, 200)
        def access(*args):
            with launch_policy.using('personal-v1'):
                self.service.install()
            return 'fixture','g'
        with patch.object(google,'access',side_effect=access),patch.object(mail,'dispatch') as send:
            self.tick()
            send.assert_not_called()
        self.assertEqual(self.draft_value()['schedule']['reason'],'release_confirmation_required')
