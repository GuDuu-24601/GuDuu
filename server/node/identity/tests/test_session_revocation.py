# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
import unittest
from dataclasses import replace
from unittest.mock import patch
from joserfc import jwt
from joserfc.jwk import RSAKey
from sqlalchemy import insert, select, update

from test_federation import Pair
from guduu_node_identity import federation, schema
from guduu_node_identity.federation_store import FederationStore
from guduu_node_identity.session_revocation import SessionRevocation, install_schema, inbox, outbox, audit
from guduu_node_identity.revocation_worker import MasRevoker, RevocationWorker
from guduu_node_identity.web import create_app


class RevocationTests(unittest.TestCase):
    def setUp(self):
        self.pair = Pair()
        self.addCleanup(self.pair.close)
        self.a, self.b = self.pair.a, self.pair.b
        for node in (self.a, self.b):
            install_schema(node.engine)
            node.revocation = SessionRevocation(node.engine, node.settings, node.federation)
            node.app = create_app(node.settings, node.engine, node.edition, node.clock,
                                  federation=node.federation, session_revocation=node.revocation)
            node.client = node.app.test_client()
        self.patch = patch.object(federation, 'exchange', self.pair.exchange)
        self.patch.start()
        self.addCleanup(self.patch.stop)
        self.address_b, _ = self.pair.complete(self.b, self.a)
        with self.a.client.session_transaction(base_url=self.a.settings.issuer) as session:
            self.address_a = session['address']

    def event(self, disabled=False):
        now = int(self.a.clock())
        self.a.revocation.revoke(self.address_a, now, disabled=disabled)
        with self.a.engine.connect() as conn:
            return dict(conn.execute(select(outbox)).mappings().first())

    def test_signed_receipt_revokes_both_identity_sessions_without_deleting_account(self):
        event = self.event()
        signed = self.a.revocation.signed(event, int(self.a.clock()))
        provider = self.b.federation.provider('peer')
        self.assertEqual(self.b.revocation.receive(signed, provider, int(self.b.clock())), 'pending')
        self.assertEqual(self.b.revocation.receive(signed, provider, int(self.b.clock())), 'pending')
        self.assertEqual(self.pair.get(self.a, '/').status_code, 302)
        self.assertEqual(self.pair.get(self.b, '/').status_code, 302)
        self.assertFalse(self.b.revocation.source_allowed(provider.issuer, self.address_a, int(self.a.clock())))
        with self.b.engine.connect() as conn:
            self.assertEqual(conn.execute(select(schema.account.c.status).where(schema.account.c.address == self.address_b)).scalar_one(), 'active')
            self.assertEqual(len(conn.execute(select(inbox)).all()), 1)

    def test_wrong_audience_replay_conflict_and_signature_rejected(self):
        event = self.event()
        now = int(self.a.clock())
        provider = self.b.federation.provider('peer')
        for change in ({'destination': self.a.settings.issuer}, {'cutoff': now + 1}):
            with self.assertRaises(ValueError):
                self.b.revocation.receive(self.a.revocation.signed({**event, **change}, now), provider, now)
        signed = self.a.revocation.signed(event, now)
        self.b.revocation.receive(signed, provider, now)
        with self.assertRaises(ValueError):
            self.b.revocation.receive(self.a.revocation.signed({**event, 'disabled': True}, now), provider, now)
        with self.assertRaises(Exception):
            self.b.revocation.receive(signed, replace(provider, public_key=self.b.settings.signing_key.public_key()), now)

    def test_delayed_delivery_worker_ack_is_separate_from_downstream_completion(self):
        event = self.event()
        provider = self.b.federation.provider('peer')
        class Downstream:
            def finish(inner, event):
                return True
        def transport(origin):
            self.assertEqual(origin, self.b.settings.issuer)
            def request(method, path, body):
                state = self.b.revocation.receive(body['event'], provider, int(self.b.clock()))
                return 200, {'state': state}
            return request
        worker = RevocationWorker(self.a.revocation, Downstream(), transport)
        worker.run_once(int(self.a.clock()))
        with self.a.engine.connect() as conn:
            self.assertEqual(conn.execute(select(outbox.c.state)).scalar_one(), 'received')
        RevocationWorker(self.b.revocation, Downstream()).run_once(int(self.b.clock()))
        worker.run_once(int(self.a.clock()))
        with self.a.engine.connect() as conn:
            self.assertEqual(conn.execute(select(outbox.c.state)).scalar_one(), 'completed')
        self.assertTrue(self.b.revocation.ready(self.address_b))
        self.assertFalse(self.b.revocation.allowed(self.address_b, int(self.b.clock())))

    def test_disabled_source_and_no_transitive_revocation(self):
        event = self.event(disabled=True)
        provider = self.b.federation.provider('peer')
        self.b.revocation.receive(self.a.revocation.signed(event, int(self.a.clock())), provider, int(self.b.clock()))
        self.assertFalse(self.b.revocation.source_allowed(provider.issuer, self.address_a, int(self.a.clock()) + 100))
        with self.assertRaises(ValueError):
            self.b.revocation.revoke(self.address_b, int(self.b.clock()))

    def test_uncertain_downstream_finish_is_not_repeated(self):
        user, session_id = '01JB0000000000000000000001', '01JB0000000000000000000002'
        calls = []
        row = {'id': session_id, 'attributes': {'user_id': user, 'finished_at': None}}
        def transport(method, path, body):
            calls.append((method, path))
            if 'by-username' in path:
                return 200, {'data': {'id': user, 'attributes': {'username': self.address_b}}}
            if method == 'POST':
                raise TimeoutError()
            return 200, {'data': [row] if '?' in path else row}
        event = {'id': 'a' * 48, 'address': self.address_b}
        adapter = MasRevoker(self.b.engine, transport)
        self.assertFalse(adapter.finish(event))
        self.assertFalse(adapter.finish(event))
        self.assertEqual(len([c for c in calls if c[0] == 'POST']), 1)

    def test_disable_preserves_operator_audit_in_same_operation(self):
        operation = self.a.revocation.revoke(self.address_a, int(self.a.clock()), disabled=True, actor=self.address_b)
        with self.a.engine.connect() as conn:
            row = conn.execute(select(audit).where(audit.c.operation == operation)).mappings().one()
            self.assertEqual(row['actor'], self.address_b)
            self.assertEqual(row['address'], self.address_a)
            self.assertTrue(row['disabled'])
            self.assertEqual(conn.execute(select(schema.account.c.status).where(schema.account.c.address == self.address_a)).scalar_one(), 'disabled')

    def test_receipt_separates_delivery_and_downstream_and_is_browser_bound(self):
        csrf = self.pair.csrf(self.a)
        response = self.pair.post(self.a, '/logout-all', {'csrf': csrf})
        self.assertEqual(response.status_code, 303)
        self.assertEqual(response.headers['Location'], '/logout-all/status')
        with self.a.client.session_transaction(base_url=self.a.settings.issuer) as session:
            operation = session['revocation_receipt']['operation']
            self.assertNotIn('address', session)
        self.assertEqual(self.pair.get(self.a, '/logout-all/status').status_code, 200)
        stranger = self.a.app.test_client()
        self.assertEqual(stranger.get('/logout-all/status?operation=' + operation, base_url=self.a.settings.issuer).status_code, 403)
        receipt = self.a.revocation.receipt(operation)
        self.assertFalse(receipt['complete'])
        self.assertEqual(receipt['pending'], 1)
        with self.a.engine.begin() as conn:
            conn.execute(update(inbox).where(inbox.c.id == operation).values(downstream='completed'))
            conn.execute(update(outbox).values(state='received'))
        self.assertFalse(self.a.revocation.receipt(operation)['complete'])
        with self.a.engine.begin() as conn:
            conn.execute(update(outbox).values(state='completed'))
        self.assertTrue(self.a.revocation.receipt(operation)['complete'])
        self.a.clock.advance(3601)
        self.assertEqual(self.pair.get(self.a, '/logout-all/status').status_code, 403)

    def test_failed_first_batch_does_not_starve_later_work_after_restart(self):
        with self.a.engine.begin() as conn:
            for i in range(21):
                conn.execute(insert(inbox).values(id=f'{i:048x}', issuer=self.a.settings.issuer,
                    subject=self.address_a, address=self.address_a, cutoff=int(self.a.clock()), disabled=False, downstream='pending'))
        seen = []
        class Downstream:
            def finish(inner, event):
                seen.append(event['id'])
                return False
        RevocationWorker(self.a.revocation, Downstream()).run_once(int(self.a.clock()))
        self.assertEqual(len(seen), 20)
        RevocationWorker(self.a.revocation, Downstream()).run_once(int(self.a.clock()))
        self.assertEqual(len(set(seen)), 21)

    def test_explicit_retry_checks_exact_session_and_old_form_cannot_authorize_again(self):
        from guduu_node_identity.revocation_worker import request_retry, steps, retry_audit
        user, sid = '01JB0000000000000000000001', '01JB0000000000000000000002'
        event = {'id': 'f' * 48, 'address': self.address_b}
        with self.b.engine.begin() as conn:
            conn.execute(insert(inbox).values(**event, issuer=self.b.settings.issuer, subject=self.address_b,
                cutoff=int(self.b.clock()), disabled=False, downstream='pending'))
        calls = []
        row = {'id': sid, 'attributes': {'user_id': user, 'finished_at': None}}
        def transport(method, path, body):
            calls.append((method, path))
            if 'by-username' in path:
                return 200, {'data': {'id': user, 'attributes': {'username': self.address_b}}}
            if method == 'POST':
                raise TimeoutError()
            return 200, {'data': [row] if '?' in path else row}
        adapter = MasRevoker(self.b.engine, transport)
        self.assertFalse(adapter.finish(event))
        request_retry(self.b.engine, event['id'], 'user-sessions', sid, 0, self.address_a, int(self.b.clock()))
        with self.assertRaises(ValueError):
            request_retry(self.b.engine, event['id'], 'user-sessions', sid, 0, self.address_a, int(self.b.clock()))
        self.assertFalse(adapter.finish(event))
        self.assertEqual(len([c for c in calls if c[0] == 'POST']), 2)
        self.assertFalse(adapter.finish(event))
        self.assertEqual(len([c for c in calls if c[0] == 'POST']), 2)
        with self.assertRaises(ValueError):
            request_retry(self.b.engine, event['id'], 'user-sessions', sid, 0, self.address_a, int(self.b.clock()))
        request_retry(self.b.engine, event['id'], 'user-sessions', sid, 1, self.address_a, int(self.b.clock()))
        row['attributes']['user_id'] = '01JB0000000000000000000003'
        with self.assertRaises(ValueError): adapter.finish(event)
        self.assertEqual(len([c for c in calls if c[0] == 'POST']), 2)
        with self.b.engine.connect() as conn:
            self.assertEqual(len(conn.execute(select(retry_audit)).all()), 2)
            self.assertEqual(conn.execute(select(steps.c.state)).scalar_one(), 'retry_requested')

    def test_worker_heartbeat_expires_and_does_not_claim_downstream_health(self):
        from guduu_node_identity.revocation_worker import worker_status
        now = int(self.a.clock())
        self.assertFalse(worker_status(self.a.engine, now)['recent'])
        class Downstream:
            def finish(inner, event): return False
        self.event()
        worker = RevocationWorker(self.a.revocation, Downstream(), lambda origin: lambda *args: (503, {}))
        worker.run_once(now)
        status = worker_status(self.a.engine, now)
        self.assertTrue(status['recent'])
        self.assertEqual(status['local'], 1)
        self.assertEqual(status['remote'], 1)
        self.assertFalse(worker_status(self.a.engine, now + 61)['recent'])

    def test_health_includes_trust_cleanup_before_it_expands_to_sessions(self):
        from guduu_node_identity.revocation_worker import worker_status
        now = int(self.b.clock())
        with self.b.engine.begin() as conn:
            self.b.revocation.queue_trust_change(conn, issuer=self.a.settings.issuer,
                address='', actor=self.address_b, now=now)
        status = worker_status(self.b.engine, now)
        self.assertEqual(status['trust'], 1)
        self.assertEqual(status['local'], 0)
        self.assertFalse(self.b.revocation.ready(self.address_b))
        class Downstream:
            def finish(inner, event): return False
        RevocationWorker(self.b.revocation, Downstream()).run_once(now)
        status = worker_status(self.b.engine, now)
        self.assertEqual(status['trust'], 0)
        self.assertEqual(status['local'], 1)
        self.assertFalse(self.b.revocation.ready(self.address_b))

    def test_manual_retry_does_not_write_when_exact_session_is_already_finished(self):
        from guduu_node_identity.revocation_worker import request_retry, steps
        user, sid = '01JB0000000000000000000001', '01JB0000000000000000000002'
        event = {'id': 'd' * 48, 'address': self.address_b}
        with self.b.engine.begin() as conn:
            conn.execute(insert(inbox).values(**event, issuer=self.b.settings.issuer, subject=self.address_b,
                cutoff=int(self.b.clock()), disabled=False, downstream='pending'))
            conn.execute(insert(steps).values(event=event['id'], kind='user-sessions', session=sid, user=user, state='uncertain'))
        request_retry(self.b.engine, event['id'], 'user-sessions', sid, 0, self.address_a, int(self.b.clock()))
        calls, listed = [], False
        def transport(method, path, body):
            nonlocal listed
            calls.append(method)
            self.assertEqual(method, 'GET')
            if 'by-username' in path:
                return 200, {'data': {'id': user, 'attributes': {'username': self.address_b}}}
            row = {'id': sid, 'attributes': {'user_id': user, 'finished_at': '2026-10-07T00:00:00Z'}}
            if '?' not in path: return 200, {'data': row}
            if '/user-sessions?' in path and not listed:
                listed = True
                return 200, {'data': [row]}
            return 200, {'data': []}
        self.assertTrue(MasRevoker(self.b.engine, transport).finish(event))
        self.assertNotIn('POST', calls)
        with self.b.engine.connect() as conn:
            self.assertEqual(conn.execute(select(steps.c.state)).scalar_one(), 'completed')

    def test_nonexistent_mas_account_requires_exact_verified_error(self):
        from guduu_node_identity.revocation_worker import MasRevoker
        import json
        event = {'id':'c'*48, 'address':self.address_b}
        adapter = MasRevoker(self.b.engine, lambda *args: (404, {'errors':[{'title':'User with username '+json.dumps(self.address_b)+' not found'}]}))
        self.assertTrue(adapter.finish(event))
        for body in ({}, {'errors':[{'title':'route not found'}]}):
            adapter = MasRevoker(self.b.engine, lambda *args: (404, body))
            with self.assertRaises(ValueError): adapter.finish(event)
