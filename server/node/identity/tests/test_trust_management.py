# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
import unittest
from sqlalchemy import select
from test_federation import Pair
from guduu_node_identity.trust_management import TrustManagement, install_schema, audit
from guduu_node_identity.web import create_app
from guduu_node_identity.federation_store import FederationStore


class TrustManagementTests(unittest.TestCase):
    def test_monitoring_is_read_only_and_only_explicit_local_operator_can_read(self):
        import tempfile
        from guduu_node_identity.node_monitor import MonitorStore
        from guduu_node_identity.session_revocation import SessionRevocation, install_schema as install_revocation
        install_revocation(self.node.engine)
        revocation = SessionRevocation(self.node.engine, self.node.settings, self.node.federation)
        with tempfile.TemporaryDirectory() as directory:
            monitor = MonitorStore(directory, 'test-node')
            monitor.install()
            now = int(self.node.clock())
            monitor.beat('monitor', now)
            monitor.beat('watchdog', now)
            monitor.observe('worker', False, now - 60, 60, 30)
            monitor.observe('worker', False, now, 60, 30)
            monitor.deliver(lambda *args: 'unknown', now, 'monitor')
            before = monitor.path.read_bytes()
            self.node.app = create_app(self.node.settings, self.node.engine, self.node.edition, self.node.clock,
                federation=self.node.federation, trust_management=self.trust, session_revocation=revocation,
                node_monitor_directory=directory)
            self.node.client = self.node.app.test_client()
            self.pair.login(self.node, 'operator@example.com')
            response = self.pair.get(self.node, '/node-admin/revocations')
            self.assertEqual(response.status_code, 200)
            self.assertIn('Node monitoring and notices', response.text)
            self.assertIn('Submission uncertain; manual review required', response.text)
            self.assertEqual(monitor.path.read_bytes(), before)
            self.node.client = self.node.app.test_client()
            self.pair.login(self.node, 'ordinary@example.com')
            self.assertEqual(self.pair.get(self.node, '/node-admin/revocations').status_code, 403)
            provider = self.node.federation.provider('peer')
            foreign = FederationStore(self.node.engine, self.node.settings).provision(provider, 'foreign-operator', now)
            # Even explicit accidental inclusion cannot elevate an external mapped identity.
            self.trust._operators = frozenset([foreign])
            with self.node.client.session_transaction(base_url=self.node.settings.issuer) as session:
                session.update(address=foreign, auth_time=now, federation_source='peer', federation_fingerprint=provider.fingerprint)
            self.assertEqual(self.pair.get(self.node, '/node-admin/revocations').status_code, 403)

    def setUp(self):
        self.pair = Pair()
        self.addCleanup(self.pair.close)
        self.node = self.pair.a
        self.pair.login(self.node, 'operator@example.com')
        with self.node.client.session_transaction(base_url=self.node.settings.issuer) as session:
            self.address = session['address']
        install_schema(self.node.engine)
        self.trust = TrustManagement(self.node.engine, self.node.federation, [self.address])
        self.node.app = create_app(self.node.settings, self.node.engine, self.node.edition,
                                   self.node.clock, federation=self.node.federation, trust_management=self.trust)
        self.node.client = self.node.app.test_client()
        self.pair.login(self.node, 'operator@example.com')

    def change(self, **overrides):
        data = dict(csrf=self.pair.csrf(self.node, '/node-admin/trust'), kind='provider', target='peer',
                    version='0', fingerprint=self.node.federation.provider('peer').fingerprint, decision='disable')
        data.update(overrides)
        return self.pair.post(self.node, '/node-admin/trust', data)

    def test_operator_ui_csrf_version_and_audit(self):
        self.assertEqual(self.pair.get(self.node, '/node-admin/trust').status_code, 200)
        self.assertEqual(self.change(csrf='bad').status_code, 400)
        self.assertEqual(self.change().status_code, 303)
        self.assertIsNone(self.trust.provider('peer'))
        self.assertEqual(self.change().status_code, 409)
        with self.node.engine.connect() as conn:
            events = conn.execute(select(audit)).mappings().all()
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]['actor'], self.address)
        self.assertEqual(self.change(version='1', decision='enable', registration='on').status_code, 303)
        self.assertTrue(self.trust.provider('peer').allow_registration)

    def test_ordinary_identity_and_expired_auth_cannot_manage(self):
        self.node.client = self.node.app.test_client()
        self.pair.login(self.node, 'ordinary@example.com')
        self.assertEqual(self.pair.get(self.node, '/node-admin/trust').status_code, 403)
        self.node.client = self.node.app.test_client()
        self.pair.login(self.node, 'operator@example.com')
        self.node.clock.advance(301)
        self.assertEqual(self.pair.get(self.node, '/node-admin/trust').status_code, 403)

    def test_disabled_provider_stops_new_login_and_existing_identity_session(self):
        provider = self.node.federation.provider('peer')
        store = FederationStore(self.node.engine, self.node.settings)
        address = store.provision(provider, 'remote-user', int(self.node.clock()))
        client = self.node.app.test_client()
        with client.session_transaction(base_url=self.node.settings.issuer) as session:
            session.update(address=address, auth_time=int(self.node.clock()), federation_source='peer', federation_fingerprint=provider.fingerprint)
        self.assertEqual(client.get('/', base_url=self.node.settings.issuer).status_code, 200)
        self.assertEqual(self.change().status_code, 303)
        self.assertEqual(client.get('/', base_url=self.node.settings.issuer).status_code, 302)
        self.assertEqual(self.pair.post(self.node, '/federation/start/peer', {'csrf': self.pair.csrf(self.node)}).status_code, 400)

    def test_link_disable_does_not_reassign_or_delete_identity(self):
        store = FederationStore(self.node.engine, self.node.settings)
        provider = self.node.federation.provider('peer')
        address = store.provision(provider, 'remote-user', int(self.node.clock()))
        self.assertEqual(self.change(kind='account', target=address).status_code, 303)
        self.assertFalse(self.trust.account_allowed(address))
        self.assertEqual(store.account(provider.issuer, 'remote-user'), address)
        self.assertEqual(self.change(kind='account', target=self.address).status_code, 404)

    def test_disabled_trust_queues_bounded_local_cleanup_and_blocks_early_reenable(self):
        from guduu_node_identity.session_revocation import SessionRevocation, install_schema as install_revocation, inbox, outbox
        from sqlalchemy import update
        install_revocation(self.node.engine)
        revocation = SessionRevocation(self.node.engine, self.node.settings, self.node.federation)
        store = FederationStore(self.node.engine, self.node.settings)
        provider = self.node.federation.provider('peer')
        now = int(self.node.clock())
        addresses = [store.provision(provider, 'remote-' + str(i), now) for i in range(21)]
        self.trust.change('provider:peer', 0, False, False, provider.fingerprint, self.address, now,
                          revocation, provider.issuer)
        self.trust.change('provider:peer', 1, True, True, provider.fingerprint, self.address, now,
                          revocation, provider.issuer)
        self.assertTrue(all(not revocation.ready(address) for address in addresses))
        self.assertTrue(revocation.ready(self.address))
        revocation.expand_trust_jobs(now)
        with self.node.engine.connect() as conn:
            self.assertEqual(len(conn.execute(select(inbox)).all()), 20)
            self.assertEqual(len(conn.execute(select(outbox)).all()), 0)
        revocation.expand_trust_jobs(now)
        revocation.expand_trust_jobs(now)
        with self.node.engine.begin() as conn:
            self.assertEqual(len(conn.execute(select(inbox)).all()), 21)
            conn.execute(update(inbox).values(downstream='completed'))
        self.assertTrue(all(revocation.ready(address) for address in addresses))
        self.assertTrue(all(not revocation.allowed(address, now) for address in addresses))

    def test_failed_policy_compare_does_not_queue_cleanup(self):
        from guduu_node_identity.session_revocation import SessionRevocation, install_schema as install_revocation, trust_jobs
        install_revocation(self.node.engine)
        revocation = SessionRevocation(self.node.engine, self.node.settings, self.node.federation)
        provider = self.node.federation.provider('peer')
        with self.assertRaises(ValueError):
            self.trust.change('provider:peer', 4, False, False, provider.fingerprint, self.address,
                              int(self.node.clock()), revocation, provider.issuer)
        with self.node.engine.connect() as conn:
            self.assertEqual(conn.execute(select(trust_jobs)).all(), [])

    def test_recovery_ui_requires_local_operator_fresh_auth_csrf_and_confirmation(self):
        from guduu_node_identity.session_revocation import SessionRevocation, install_schema as install_revocation, inbox
        from guduu_node_identity.revocation_worker import steps
        from sqlalchemy import insert
        install_revocation(self.node.engine)
        revocation = SessionRevocation(self.node.engine, self.node.settings, self.node.federation)
        self.node.app = create_app(self.node.settings, self.node.engine, self.node.edition, self.node.clock,
            federation=self.node.federation, trust_management=self.trust, session_revocation=revocation)
        self.node.client = self.node.app.test_client()
        self.pair.login(self.node, 'operator@example.com')
        event, sid, user = 'e' * 48, '01JB0000000000000000000001', '01JB0000000000000000000002'
        with self.node.engine.begin() as conn:
            conn.execute(insert(inbox).values(id=event, issuer=self.node.settings.issuer, subject='target', address=None,
                cutoff=int(self.node.clock()), disabled=False, downstream='pending'))
            conn.execute(insert(steps).values(event=event, kind='user-sessions', session=sid, user=user, state='uncertain'))
        response = self.pair.get(self.node, '/node-admin/revocations')
        self.assertEqual(response.status_code, 200)
        self.assertIn('Verify and retry once', response.text)
        data = dict(event=event, kind='user-sessions', session=sid, version='0', confirm='retry', csrf='bad')
        self.assertEqual(self.pair.post(self.node, '/node-admin/revocations/retry', data).status_code, 400)
        data['csrf'] = self.pair.csrf(self.node, '/node-admin/revocations')
        self.assertEqual(self.pair.post(self.node, '/node-admin/revocations/retry', {**data, 'confirm':''}).status_code, 400)
        self.assertEqual(self.pair.post(self.node, '/node-admin/revocations/retry', data).status_code, 303)
        self.assertEqual(self.pair.post(self.node, '/node-admin/revocations/retry', data).status_code, 409)
        self.node.clock.advance(301)
        self.assertEqual(self.pair.get(self.node, '/node-admin/revocations').status_code, 403)
        self.node.client = self.node.app.test_client()
        self.pair.login(self.node, 'ordinary@example.com')
        self.assertEqual(self.pair.get(self.node, '/node-admin/revocations').status_code, 403)
