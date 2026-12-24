# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Real disposable SQLite admission with fake metered provider, no network."""
import json
import hashlib
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from guduu_personal.accounts import personal_database
from guduu_personal.prompts import prompt_amplifier_api as api


class Rejected(Exception):
    def __init__(self, code, status=400):
        self.code, self.status = code, status
        super().__init__(code)


class API(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / 'personal.sqlite3'
        self.account = dict(enabled=True, thread='thread', revision='revision', source='platform')
        self.app = SimpleNamespace(Rejected=Rejected,
            database=lambda **kw: personal_database.transaction(self.path, **kw),
            binding=lambda a: a['source'],
            seal=lambda actor, aad, value: json.dumps(value),
            unseal=lambda actor, aad, value: json.loads(value),
            model_settings=Mock(side_effect=lambda *a, **kw: {'_optional_dispatch': ('amplifier',), '_meter': SimpleNamespace(before_dispatch=None)}))
        with self.app.database() as c:
            c.execute('CREATE TABLE accounts(actor TEXT PRIMARY KEY, document TEXT)')
            for actor in ('one', 'two'):
                c.execute('INSERT INTO accounts VALUES (?,?)', (actor, json.dumps(self.account)))
        self.env = patch.dict('os.environ', PERSONAL_PROMPT_AMPLIFIER='1', PERSONAL_PROMPT_AMPLIFIER_SILENT='1')
        self.env.start(); self.addCleanup(self.env.stop)
        self.body = dict(action='amplify', revision='revision', thread='thread', id='a'*32,
                         draft='  Explain this error\n', consent=True, mode='visible',
                         ambition='standard', input_kind='text')
        self.spec = dict(goal='Explain the error', scope='Current draft only', constraints=[],
                         outputForm='Explanation', acceptance='Ask for the missing error',
                         ambition='standard', sources=['draft'])

    def request(self, **changes):
        return api.handle(self.app, 'one', dict(self.body, **changes))['amplification']

    def poll(self, actor='one'):
        return api.handle(self.app, actor, {k:self.body[k] for k in
            ('revision','thread','id')} | {'action':'amplify_status'})['amplification']

    def admit(self):
        with patch.object(api.threading, 'Thread') as thread:
            result = self.request()
            self.worker_args = thread.call_args.kwargs['args']
        return result

    def run_worker(self, callback=None):
        response = SimpleNamespace(status_code=200, content=b'{}', json=lambda: {
            'choices':[{'finish_reason':'stop','message':{'content':json.dumps(self.spec)}}]})
        with patch.object(api, 'post', side_effect=callback or (lambda *a, **kw: response)) as post:
            api._run(*self.worker_args)
        return post

    def seed_history(self, actor='one', thread='thread', text='Previous user request', **changes):
        identity = 'd'*32
        value = dict(text=text, **changes)
        with self.app.database() as c:
            c.execute('CREATE TABLE IF NOT EXISTS turns(actor TEXT,id TEXT,thread TEXT,status TEXT,document TEXT)')
            c.execute('INSERT INTO turns VALUES (?,?,?,?,?)',(actor,identity,thread,'succeeded',json.dumps(value)))
        return [{'id':identity,'sha256':hashlib.sha256(text.encode()).hexdigest()}]

    def local_source(self, **changes):
        text='Budget 20, deadline Friday.'
        return dict(id='e'*32,text=text,label='scan.pdf',extraction='ocr',
                    sha256=hashlib.sha256(text.encode()).hexdigest(),original_sha256='f'*64,**changes)

    def test_local_extraction_is_bounded_unverified_evidence(self):
        self.body['context_local']=[self.local_source()]
        self.spec['sources'].append('local:'+'e'*32)
        self.admit()
        post=self.run_worker()
        evidence=json.loads(post.call_args.kwargs['messages'][1]['content'])['evidence']
        self.assertIn('original file not verified by server',evidence['local:'+'e'*32])
        self.assertTrue(evidence['local:'+'e'*32].endswith('Budget 20, deadline Friday.'))
        self.assertEqual(self.poll()['status'],'ready')
        check={k:self.body[k] for k in ('revision','thread','context_local')}
        self.assertTrue(api.handle(self.app,'one',dict(check,action='amplify_context_check'))['amplifier_context_valid'])
        with self.assertRaises(Rejected): self.request(context_local=[dict(self.local_source(),original_sha256='0'*64)])

    def test_invalid_local_sources_never_dispatch(self):
        valid=self.local_source()
        for value in (None,{},[valid]*2,[dict(valid,text='changed')],
                      [dict(valid,extraction='image')],[dict(valid,original_sha256='bad')],
                      [dict(valid,label='x'*161)],[dict(valid,text='x'*3801)],
                      [dict(valid,text='\ud800')],[dict(valid,extra=True)]):
            with self.subTest(value=repr(value)[:60]),self.assertRaises(Rejected): self.request(context_local=value)
        with self.assertRaises(Rejected): self.request(context_local=[valid],mode='silent')
        with self.assertRaises(Rejected):
            self.request(context_local=[valid],context_turns=[{'id':str(i)*32,'sha256':'a'*64} for i in range(3)])
        self.app.model_settings.assert_not_called()

    def test_explicit_history_reaches_prompt_and_supports_known_citation(self):
        self.body['context_turns'] = self.seed_history()
        self.spec['sources'].append('history:'+'d'*32)
        self.admit()
        post = self.run_worker()
        evidence = json.loads(post.call_args.kwargs['messages'][1]['content'])['evidence']
        self.assertEqual(evidence,{'history:'+'d'*32:'Previous user request'})
        self.assertEqual(self.poll()['status'],'ready')

    def test_foreign_or_other_thread_context_denied_before_dispatch(self):
        self.body['context_turns'] = self.seed_history(actor='two')
        with self.assertRaisesRegex(Rejected,'CONTEXT_CHANGED'): self.admit()
        with self.app.database() as c: c.execute("UPDATE turns SET actor='one',thread='other'")
        with self.assertRaisesRegex(Rejected,'CONTEXT_CHANGED'): self.admit()

    def test_history_text_change_invalidates_selected_digest(self):
        self.body['context_turns'] = self.seed_history()
        with self.app.database() as c: c.execute('UPDATE turns SET document=?',(json.dumps({'text':'changed'}),))
        with self.assertRaisesRegex(Rejected,'CONTEXT_CHANGED'): self.admit()

    def test_history_revocation_before_worker_denies_model_and_poll(self):
        self.body['context_turns'] = self.seed_history()
        self.admit()
        with self.app.database() as c: c.execute('DELETE FROM turns')
        self.run_worker().assert_not_called()
        with self.assertRaisesRegex(Rejected,'CONTEXT_CHANGED'): self.poll()

    def test_history_revision_attachment_and_silent_mode_rejected(self):
        self.body['context_turns'] = self.seed_history(memory_revision=1)
        with self.assertRaisesRegex(Rejected,'CONTEXT_CHANGED'): self.admit()
        with self.app.database() as c: c.execute('UPDATE turns SET document=?',(json.dumps({'text':'Previous user request','attachments':[{'id':'file'}]}),))
        with self.assertRaisesRegex(Rejected,'CONTEXT_UNAVAILABLE'): self.admit()
        with self.assertRaisesRegex(Rejected,'INVALID_REQUEST'): self.request(mode='silent')

    def test_invalid_context_selection_never_admits(self):
        with patch.object(api.threading, 'Thread') as thread:
            for value in (None, 'text', ['a'*32], [{'id':'a'*32}], [{'id':'a'*32,'sha256':'x'*64}],
                          [{'id':'a'*32,'sha256':'b'*64}]*2):
                with self.subTest(value=value), self.assertRaises(Rejected):
                    self.request(context_turns=value)
            thread.assert_not_called()

    def test_history_changed_during_model_never_publishes_ready(self):
        self.body['context_turns'] = self.seed_history()
        self.admit()
        def revoke(*args, **kwargs):
            with self.app.database() as c: c.execute('DELETE FROM turns')
            return SimpleNamespace(status_code=200, content=b'{}', json=lambda:{
                'choices':[{'finish_reason':'stop','message':{'content':json.dumps(self.spec)}}]})
        self.run_worker(revoke)
        with self.app.database() as c:
            value = json.loads(c.execute('SELECT document FROM prompt_amplifications').fetchone()['document'])
            self.assertEqual(value['result']['status'],'fallback')

    def test_context_is_not_read_without_opt_in(self):
        self.seed_history()
        self.admit(); post = self.run_worker()
        self.assertEqual(json.loads(post.call_args.kwargs['messages'][1]['content'])['evidence'],{})

    def test_pending_and_duplicate_have_one_admission(self):
        self.assertEqual(self.admit()['status'], 'pending')
        try:
            with patch.object(api.threading, 'Thread') as thread:
                self.assertEqual(self.request()['status'], 'pending')
                thread.assert_not_called()
            self.assertEqual(self.request(id='b'*32)['reason'], 'rate_limited')
            with self.assertRaisesRegex(Rejected, 'REQUEST_CONFLICT'):
                self.request(draft='Different draft')
        finally:
            self.run_worker()
        self.assertEqual(self.poll()['status'], 'ready')
        self.assertEqual(self.poll()['original'], self.body['draft'])

    def test_other_account_cannot_read_attempt(self):
        self.admit(); self.run_worker()
        with self.assertRaisesRegex(Rejected, 'NOT_FOUND'):
            self.poll('two')

    def test_two_explicit_tiers_allowed_but_third_is_rate_limited(self):
        self.admit(); self.run_worker()
        self.body.update(id='b'*32, ambition='ambitious')
        self.spec['ambition'] = 'ambitious'
        self.assertEqual(self.admit()['status'], 'pending')
        self.run_worker()
        self.assertEqual(self.request(id='c'*32, ambition='conservative')['reason'], 'rate_limited')

    def test_invalid_requests_never_start_worker(self):
        with patch.object(api.threading, 'Thread') as thread:
            for extra in ({'consent':False}, {'actor':'two'}, {'sources':['draft']},
                          {'mode':[]}, {'ambition':{}}, {'id':'bad'}, {'draft':' '}):
                with self.subTest(extra=extra), self.assertRaises(Rejected):
                    self.request(**extra)
            thread.assert_not_called()

    def test_skip_and_silent_gate(self):
        with patch.object(api.threading, 'Thread') as thread:
            for kind in ('voice_direct','structured','room','encrypted'):
                self.assertEqual(self.request(input_kind=kind)['status'], 'skipped')
            self.assertEqual(self.request(draft='/help')['status'], 'skipped')
            self.assertEqual(self.request(mode='silent', ambition='ambitious')['status'], 'fallback')
            thread.assert_not_called()

    def test_expired_attempt_never_dispatches_or_replays(self):
        self.admit()
        with patch.object(api.time, 'time', return_value=time.time()+4):
            post = self.run_worker()
            post.assert_not_called()
            self.assertEqual(self.poll()['reason'], 'deadline')
            with patch.object(api.threading, 'Thread') as thread:
                self.request(); thread.assert_not_called()

    def test_provider_uncertainty_is_terminal(self):
        self.admit()
        def fail(*a, **kw):
            raise TimeoutError('private provider diagnostic')
        self.run_worker(fail)
        value = self.poll()
        self.assertEqual(value['reason'], 'provider_failure')
        self.assertNotIn('private', json.dumps(value))
        with patch.object(api.threading, 'Thread') as thread:
            self.request(); thread.assert_not_called()

    def test_account_change_before_dispatch(self):
        self.admit()
        with self.app.database() as c:
            c.execute('UPDATE accounts SET document=? WHERE actor=?',
                      (json.dumps(dict(self.account, revision='changed')), 'one'))
        self.run_worker().assert_not_called()
        with self.assertRaisesRegex(Rejected, 'CHANGED'):
            self.poll()

    def test_unmetered_model_never_dispatches(self):
        self.admit()
        self.app.model_settings.side_effect = lambda *a, **kw: {}
        self.run_worker().assert_not_called()
        self.assertEqual(self.poll()['status'], 'fallback')

    def test_thread_start_failure_retains_nonreplayable_receipt(self):
        with patch.object(api.threading, 'Thread') as thread:
            thread.return_value.start.side_effect = RuntimeError('worker unavailable')
            self.assertEqual(self.request()['reason'], 'worker_unavailable')
        with patch.object(api.threading, 'Thread') as thread:
            self.assertEqual(self.request()['status'], 'fallback')
            thread.assert_not_called()

    def test_deleted_account_is_never_recreated(self):
        self.admit()
        with self.app.database() as c:
            c.execute('DELETE FROM accounts WHERE actor=?', ('one',))
        self.run_worker().assert_not_called()
        with self.app.database() as c:
            self.assertIsNone(c.execute('SELECT 1 FROM accounts WHERE actor=?', ('one',)).fetchone())

    def test_concurrent_requests_only_start_one_worker(self):
        barrier = threading.Barrier(2)
        results, errors = [], []
        def send():
            try:
                barrier.wait(2)
                results.append(self.request())
            except Exception as exc:
                errors.append(exc)
        # Patch only worker construction, retaining real concurrent callers.
        real_thread = threading.Thread
        with patch.object(api.threading, 'Thread') as worker:
            callers = [real_thread(target=send) for _ in range(2)]
            for caller in callers: caller.start()
            for caller in callers: caller.join(3)
            self.worker_args = worker.call_args.kwargs['args']
            started = worker.call_count
        self.run_worker()
        self.assertEqual(errors, [])
        self.assertEqual(len(results), 2)
        self.assertEqual(started, 1)

    def test_late_response_cannot_publish_ready(self):
        self.admit()
        def late(*a, **kw):
            self.worker_args[2]['deadline'] = time.time() - 1
            return SimpleNamespace(status_code=200, content=b'{}', json=lambda: {
                'choices':[{'finish_reason':'stop','message':{'content':json.dumps(self.spec)}}]})
        self.run_worker(late)
        self.assertEqual(self.poll()['reason'], 'deadline')
        self.assertIsNone(self.poll()['intent_spec'])

    def test_content_expiry_retains_no_replay_tombstone(self):
        self.admit(); self.run_worker()
        with patch.object(api.time, 'time', return_value=time.time()+86401):
            self.assertEqual(self.poll()['reason'], 'expired')
            with patch.object(api.threading, 'Thread') as thread:
                self.assertEqual(self.request()['reason'], 'expired')
                thread.assert_not_called()
        with self.app.database() as c:
            row = c.execute('SELECT document FROM prompt_amplifications WHERE actor=?', ('one',)).fetchone()
            self.assertNotIn('Explain this error', row['document'])
            self.assertNotIn('constraints', row['document'])

    def test_thread_deletion_redacts_only_owner_and_fences_late_worker(self):
        self.admit()
        with self.app.database() as c:
            api.redact_thread(self.app, c, 'two', 'thread')
            self.assertEqual(c.execute('SELECT status FROM prompt_amplifications').fetchone()['status'], 'pending')
            api.redact_thread(self.app, c, 'one', 'thread')
        self.run_worker().assert_not_called()
        with self.app.database() as c:
            row = c.execute('SELECT * FROM prompt_amplifications').fetchone()
            self.assertEqual(row['status'], 'expired')
            self.assertNotIn(self.body['draft'].strip(), row['document'])
        self.assertEqual(self.poll()['reason'], 'expired')

    def test_worker_purge_handles_expiry_and_account_removal_without_model(self):
        self.assertEqual(api.purge(self.app), 0)
        self.admit(); self.run_worker()
        self.assertEqual(api.purge(self.app), 0)
        with self.app.database() as c:
            c.execute('DELETE FROM accounts WHERE actor=?', ('one',))
        self.assertEqual(api.purge(self.app), 1)
        self.assertEqual(api.purge(self.app), 0)
        with self.app.database() as c:
            self.assertNotIn('Explain this error', c.execute('SELECT document FROM prompt_amplifications').fetchone()['document'])

    def test_request_returns_while_model_is_blocked(self):
        entered, release, finished = threading.Event(), threading.Event(), threading.Event()
        original = api._run
        def worker(*args):
            try:
                original(*args)
            finally:
                finished.set()
        def wait(*args, **kwargs):
            entered.set(); release.wait(5)
            raise TimeoutError()
        with patch.object(api, '_run', side_effect=worker), patch.object(api, 'post', side_effect=wait):
            try:
                self.assertEqual(self.request()['status'], 'pending')
                self.assertTrue(entered.wait(2))
                self.assertEqual(self.poll()['status'], 'pending')
            finally:
                release.set(); self.assertTrue(finished.wait(3))


if __name__ == '__main__':
    unittest.main()
