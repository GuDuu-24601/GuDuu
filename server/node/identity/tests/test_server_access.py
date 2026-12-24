# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Server admission with real signed source identities and atomic invitations."""
from unittest.mock import patch
from urllib.parse import urlencode, urlsplit, parse_qs
import unittest
from sqlalchemy import select, update
from test_federation import Pair
from guduu_node_identity import federation
from guduu_node_identity.web import create_app
from guduu_node_identity.federation_store import FederationStore, links
from guduu_node_identity.server_access import ServerAccess, install_schema, invitations

class ServerAccessTests(unittest.TestCase):
    def setUp(self):
        self.pair = Pair()
        self.addCleanup(self.pair.close)
        self.a, self.b = self.pair.a, self.pair.b
        self.pair.login(self.a)
        with self.a.client.session_transaction(base_url=self.a.settings.issuer) as state:
            self.subject = state['address']
        self.patcher = patch.object(federation, 'exchange', self.pair.exchange)
        self.patcher.start(); self.addCleanup(self.patcher.stop)
        install_schema(self.b.engine)
        self.configure('invite')

    def configure(self, mode):
        self.access = ServerAccess(self.b.engine, mode)
        self.discovery = {'origin':'https://target.example', 'oauth_clients':{'https://shell.example':'registered'}}
        self.b.app = create_app(self.b.settings, self.b.engine, self.b.edition, clock=self.b.clock,
            federation=self.b.federation, server_access=self.access, connection_discovery=self.discovery)
        self.b.app.testing = True
        self.b.client = self.b.app.test_client()

    def complete(self, code='', subject=None):
        start = self.pair.post(self.b, '/federation/start/peer', {'csrf':self.pair.csrf(self.b),
            'source_subject':subject or self.subject, 'return_origin':'https://shell.example', 'server_invitation':code})
        self.assertEqual(start.status_code, 302)
        # Source account must match the exact original identity, never an email alias.
        self.assertEqual(parse_qs(urlsplit(start.location).query)['login_hint'], [subject or self.subject])
        source = self.pair.get(self.a, start.location)
        self.assertEqual(source.status_code, 200)  # Existing exact account needs consent, not OTP.
        data = {k: v[0] for k, v in parse_qs(urlsplit(start.location).query).items()}
        data.update(csrf=self.pair.csrf(self.a), decision='allow')
        authorized = self.pair.post(self.a, '/oauth2/authorize', data)
        self.assertEqual(authorized.status_code, 302)
        callback = authorized.location
        return self.pair.get(self.b, callback)

    def test_existing_session_older_than_ten_minutes_connects(self):
        self.configure('public')
        self.a.clock.advance(1200)
        self.b.clock.advance(1200)
        response = self.complete()
        self.assertEqual(response.status_code, 302)
        self.assertTrue(response.location.startswith("https://shell.example/login?"))

    def test_exact_connection_reuses_session_but_wrong_account_requires_login(self):
        start = self.pair.post(self.b, '/federation/start/peer', {'csrf': self.pair.csrf(self.b),
            'source_subject': self.subject, 'return_origin': 'https://shell.example'})
        self.assertNotIn('prompt', parse_qs(urlsplit(start.location).query))
        self.assertEqual(self.pair.get(self.a, start.location).status_code, 200)
        with self.a.client.session_transaction(base_url=self.a.settings.issuer) as state:
            state.pop('address', None)
        self.assertEqual(self.pair.get(self.a, start.location).status_code, 302)

    def test_failed_invitation_returns_only_to_registered_shell_and_keeps_mapping_empty(self):
        intent = '01234567-89ab-cdef'
        start = self.pair.post(self.b, '/federation/start/peer', {'csrf': self.pair.csrf(self.b),
            'source_subject': self.subject, 'return_origin': 'https://shell.example', 'connection_intent': intent})
        params = {k:v[0] for k,v in parse_qs(urlsplit(start.location).query).items()}
        params.update(csrf=self.pair.csrf(self.a), decision='allow')
        authorized = self.pair.post(self.a, '/oauth2/authorize', params)
        result = self.pair.get(self.b, authorized.location)
        self.assertEqual(result.status_code, 302)
        self.assertEqual(result.location, 'https://shell.example/universe#connection_failed=' + intent)
        with self.b.engine.connect() as conn:
            self.assertEqual(conn.execute(select(links)).all(), [])

    def test_public_connection_returns_to_registered_shell_server_home_login(self):
        self.configure('public')
        result = self.complete()
        self.assertEqual(result.status_code,302)
        url=urlsplit(result.location)
        self.assertEqual(url.scheme+'://'+url.netloc,'https://shell.example')
        self.assertEqual(parse_qs(url.query), {'continue':['1'],'node':['https://target.example']})
        self.assertIn('account=',url.fragment)
        with self.b.engine.connect() as conn:
            self.assertEqual(len(conn.execute(select(links)).all()),1)

    def test_invite_required_cannot_be_bypassed_through_legacy_federation_start(self):
        callback=self.pair.source_callback(self.a,self.pair.start(self.b))
        self.assertEqual(self.pair.get(self.b,callback).status_code,403)
        with self.b.engine.connect() as conn:
            self.assertEqual(conn.execute(select(links)).all(),[])

    def test_invitation_consumed_with_mapping_and_existing_member_can_return(self):
        code=self.access.create(self.b.federation.provider('peer'),self.subject,self.subject,self.b.clock())
        self.assertEqual(self.complete(code).status_code,302)
        with self.b.engine.connect() as conn:
            self.assertEqual(conn.execute(select(invitations.c.state)).scalar_one(),'accepted')
        self.a.clock.advance(61); self.b.clock.advance(61)
        self.assertEqual(self.complete().status_code,302)

    def test_expired_and_revoked_invitations_deny_new_mapping(self):
        for mode in ('expired','revoked'):
            code=self.access.create(self.b.federation.provider('peer'),self.subject,self.subject,self.b.clock())
            with self.b.engine.begin() as conn:
                conn.execute(update(invitations).values(**({'expires_at':0} if mode=='expired' else {'state':'revoked'})))
            self.a.clock.advance(61); self.b.clock.advance(61)
            self.assertEqual(self.complete(code).status_code,403)
        with self.b.engine.connect() as conn:
            self.assertEqual(conn.execute(select(links)).all(),[])

    def test_invitation_wrong_recipient_does_not_consume(self):
        code=self.access.create(self.b.federation.provider('peer'),self.subject,self.subject,self.b.clock())
        store=FederationStore(self.b.engine,self.b.settings)
        with self.assertRaises(ValueError):
            store.provision(self.b.federation.provider('peer'),'another-subject',self.b.clock(),admission=self.access,invitation=code)
        with self.b.engine.connect() as conn:
            self.assertEqual(conn.execute(select(invitations.c.state)).scalar_one(),'pending')
            self.assertEqual(conn.execute(select(links)).all(),[])

    def test_open_redirect_unknown_issuer_and_anonymous_admin_denied(self):
        for issuer,shell in [(self.a.settings.issuer,'https://evil.example'),('https://unknown.example','https://shell.example')]:
            result=self.pair.get(self.b,'/connect?'+urlencode({'issuer':issuer,'subject':self.subject,'shell':shell}))
            self.assertEqual(result.status_code,403)
        result=self.pair.post(self.b,'/federation/start/peer',{'csrf':self.pair.csrf(self.b),'source_subject':self.subject,'return_origin':'https://evil.example'})
        self.assertEqual(result.status_code,400)
        self.assertEqual(self.pair.get(self.b,'/node-admin/server-invitations').status_code,404)

    def test_invitation_mode_does_not_allow_email_registration_bypass(self):
        self.assertEqual(self.pair.login(self.b,'new@example.com').status_code,403)

    def test_connection_page_preserves_original_login_layout(self):
        result=self.pair.get(self.b,'/connect?'+urlencode({'issuer':self.a.settings.issuer,'subject':self.subject,'shell':'https://shell.example'}))
        self.assertEqual(result.status_code,200)
        html=result.get_data(as_text=True)
        self.assertIn('login-body-card',html)
        self.assertIn('name="server_invitation"',html)
        self.assertIn('name="source_subject"',html)

    def test_operator_invitation_management_requires_local_fresh_auth_and_csrf(self):
        from guduu_node_identity.trust_management import TrustManagement, install_schema as install_trust
        self.configure('public')
        self.pair.login(self.b, 'operator@example.com')
        with self.b.client.session_transaction(base_url=self.b.settings.issuer) as state:
            operator = state['address']
        install_trust(self.b.engine)
        trust = TrustManagement(self.b.engine, self.b.federation, [operator])
        self.b.app = create_app(self.b.settings, self.b.engine, self.b.edition, clock=self.b.clock,
            federation=self.b.federation, server_access=self.access, connection_discovery=self.discovery, trust_management=trust)
        self.b.client = self.b.app.test_client()
        self.pair.login(self.b, 'operator@example.com')
        path = '/node-admin/server-invitations'
        self.assertEqual(self.pair.get(self.b, path).status_code, 200)
        data = {'action':'create', 'provider':'peer', 'subject':self.subject, 'csrf':'wrong'}
        self.assertEqual(self.pair.post(self.b, path, data).status_code, 400)
        data['csrf'] = self.pair.csrf(self.b, path)
        self.assertEqual(self.pair.post(self.b, path, data).status_code, 200)
        with self.b.engine.connect() as conn:
            row = conn.execute(select(invitations)).mappings().one()
        self.assertEqual(row['subject'], self.subject)
        self.assertEqual(self.pair.post(self.b, path, {'action':'revoke', 'invitation':row['digest'], 'csrf':data['csrf']}).status_code, 200)
        with self.b.engine.connect() as conn:
            self.assertEqual(conn.execute(select(invitations.c.state)).scalar_one(), 'revoked')
        self.b.clock.advance(301)
        self.assertEqual(self.pair.get(self.b, path).status_code, 403)
        self.b.client = self.b.app.test_client()
        self.pair.login(self.b, 'ordinary@example.com')
        self.assertEqual(self.pair.get(self.b, path).status_code, 403)

    def test_mapping_failure_rolls_back_invitation_acceptance(self):
        code = self.access.create(self.b.federation.provider('peer'), self.subject, self.subject, self.b.clock())
        with self.assertRaises(RuntimeError):
            with self.b.engine.begin() as conn:
                self.access.admit(conn, self.b.federation.provider('peer'), self.subject, code, self.b.clock())
                raise RuntimeError('Synthetic mapping transaction failure')
        with self.b.engine.connect() as conn:
            self.assertEqual(conn.execute(select(invitations.c.state)).scalar_one(), 'pending')
