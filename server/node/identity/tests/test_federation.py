# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Two independent nodes; real signed OIDC codes, no identity/email shortcut."""
import base64
from dataclasses import replace
import hashlib
from html import unescape
import os
import re
import threading
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlencode, urlsplit

from cryptography.hazmat.primitives.asymmetric import rsa
from flask import Flask
from joserfc import jwt
from joserfc.jwk import RSAKey
from sqlalchemy import select, update
from werkzeug.serving import make_server, WSGIRequestHandler

from helpers import Harness
from guduu_editions import Capability, EditionAssembly
from guduu_node_identity.web import create_app
from guduu_node_identity.settings import ClientRegistration
from guduu_node_identity.federation_config import Federation, Provider
from guduu_node_identity.federation_store import install_schema, FederationStore, transactions, links
from guduu_node_identity import federation, schema

SECRET = 'f' * 40


class QuietHandler(WSGIRequestHandler):
    def log(self, *args, **kwargs):
        pass


class Pair:
    def __init__(self, live=False):
        self.a, self.b = Harness(), Harness()
        self.servers = []
        for node, name in ((self.a, 'guduu'), (self.b, 'muuzi')):
            issuer = 'https://' + name + '.example'
            if live:
                server = make_server('127.0.0.1', 0, Flask(name), threaded=True, request_handler=QuietHandler)
                issuer = ('http://127.0.0.1:' if name == 'guduu' else 'http://localhost:') + str(server.server_port)
                self.servers.append(server)
            node.settings = replace(node.settings, issuer=issuer, server_name=name + '.example', signing_key=rsa.generate_private_key(public_exponent=65537, key_size=2048))
            node.policy.requirements = replace(node.policy.requirements, allow_trusted_node_login=True)
            node.edition = EditionAssembly('global', {Capability.IDENTITY_POLICY: node.policy, Capability.MESSAGE_DELIVERY: node.mailbox})
            install_schema(node.engine)
        for target, source, name in ((self.a, self.b, 'MuuZI'), (self.b, self.a, 'GuDuu')):
            provider = Provider('peer', name, source.settings.issuer, 'peer-client', SECRET, source.settings.signing_key.public_key(), True)
            client = ClientRegistration('peer-client', hashlib.sha256(SECRET.encode()).digest(), (source.settings.issuer + '/federation/callback/peer',))
            target.federation = Federation((provider,), (client,))
            self.rebuild(target)
        for server, node in zip(self.servers, (self.a, self.b)):
            server.app = node.app
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()

    def rebuild(self, node):
        node.app = create_app(node.settings, node.engine, node.edition, clock=node.clock, federation=node.federation)
        node.app.testing = True
        node.client = node.app.test_client()

    def close(self):
        for server in self.servers:
            server.shutdown()
            server.server_close()
        for node in (self.a, self.b):
            node.engine.dispose()

    def get(self, node, path):
        return node.client.get(path, base_url=node.settings.issuer)

    def post(self, node, path, data):
        return node.client.post(path, data=data, base_url=node.settings.issuer)

    def csrf(self, node, path='/login'):
        text = self.get(node, path).get_data(as_text=True)
        return re.search(r'name="csrf" value="([^"]+)"', text).group(1)

    def login(self, node, email='same@example.com'):
        token = self.csrf(node)
        self.post(node, '/login', {'csrf': token, 'email': email})
        return self.post(node, '/login/verify', {'csrf': token, 'code': node.mailbox.last_code(email)})

    def start(self, target):
        return self.post(target, '/federation/start/peer', {'csrf': self.csrf(target)}).location

    def source_callback(self, source, url):
        response = self.get(source, url)
        assert response.status_code == 302, response.get_data(as_text=True)[-2400:]
        logged = self.login(source)
        consent = self.get(source, logged.location)
        assert consent.status_code == 200, consent.get_data(as_text=True)[-2400:]
        data = {k: v[0] for k, v in parse_qs(urlsplit(url).query).items()}
        data.update(csrf=self.csrf(source), decision='allow')
        response = self.post(source, '/oauth2/authorize', data)
        assert response.status_code == 302, response.get_data(as_text=True)[-2400:]
        return response.location

    def exchange(self, provider, code, verifier, callback):
        node = self.a if provider.issuer == self.a.settings.issuer else self.b
        # Independent backend request; it does not carry the source browser cookie.
        response = node.app.test_client().post('/oauth2/token', base_url=node.settings.issuer,
            headers={'Authorization': 'Basic ' + base64.b64encode(('peer-client:' + SECRET).encode()).decode()},
            data={'grant_type': 'authorization_code', 'code': code, 'code_verifier': verifier, 'redirect_uri': callback})
        assert response.status_code == 200, response.json
        return response.json['id_token']

    def complete(self, target, source):
        callback = self.source_callback(source, self.start(target))
        response = self.get(target, callback)
        assert response.status_code == 302, response.get_data(as_text=True)[-2400:]
        with target.client.session_transaction(base_url=target.settings.issuer) as session:
            address = session['address']
        return address, callback


class FederationFlowTests(unittest.TestCase):
    def setUp(self):
        self.pair = Pair()
        self.addCleanup(self.pair.close)
        self.exchange = patch.object(federation, 'exchange', self.pair.exchange)
        self.exchange.start()
        self.addCleanup(self.exchange.stop)
        self.a, self.b = self.pair.a, self.pair.b

    def test_bidirectional_login_and_email_isolation(self):
        self.pair.login(self.a)
        with self.a.client.session_transaction(base_url=self.a.settings.issuer) as session:
            local = session['address']
        mapped, _ = self.pair.complete(self.a, self.b)
        self.assertNotEqual(local, mapped)
        with self.a.engine.connect() as conn:
            self.assertEqual(conn.execute(select(schema.email.c.address)).scalar_one(), local)
            self.assertEqual(conn.execute(select(links.c.address)).scalar_one(), mapped)
        # Use the local source account, not the external session created above.
        self.a.clock.advance(61)
        self.b.clock.advance(61)
        reverse, _ = self.pair.complete(self.b, self.a)
        self.assertNotEqual(reverse, local)

    def test_web_return_binds_federated_account_instead_of_existing_sso(self):
        self.a.settings = replace(self.a.settings, web_client_url='https://app.example')
        self.pair.rebuild(self.a)
        self.pair.login(self.a)
        with self.a.client.session_transaction(base_url=self.a.settings.issuer) as session:
            local = session['address']
        callback = self.pair.source_callback(self.b, self.pair.start(self.a))
        response = self.pair.get(self.a, callback)
        with self.a.client.session_transaction(base_url=self.a.settings.issuer) as session:
            mapped = session['address']
        self.assertNotEqual(local, mapped)
        self.assertEqual(response.location, 'https://app.example/login?continue=1#account=' + mapped)

    def test_local_mas_flow_uses_mapped_subject_without_claiming_otp(self):
        address, _ = self.pair.complete(self.a, self.b)
        verifier, challenge = self.a.pkce()
        url = self.a.authorize_url(challenge)  # standard local MAS registration
        response = self.pair.get(self.a, url)
        code = parse_qs(urlsplit(response.location).query)['code'][0]
        response = self.a.client.post('/oauth2/token', base_url=self.a.settings.issuer,
            headers={'Authorization': 'Basic ' + base64.b64encode(b'mas:' + b's'*40).decode()},
            data={'grant_type':'authorization_code', 'code':code, 'code_verifier':verifier, 'redirect_uri':self.a.settings.client.redirect_uris[0]})
        token = jwt.decode(response.json['id_token'], RSAKey.import_key(self.a.settings.signing_key.public_key()), algorithms=['RS256'])
        self.assertEqual(token.claims['sub'], address)
        self.assertNotIn('amr', token.claims)
        self.assertNotIn('email', token.claims)

    def test_replay_and_other_browser_rejected(self):
        callback = self.pair.source_callback(self.b, self.pair.start(self.a))
        self.assertEqual(self.a.app.test_client().get(callback, base_url=self.a.settings.issuer).status_code, 400)
        self.assertEqual(self.pair.get(self.a, callback).status_code, 302)
        self.assertEqual(self.pair.get(self.a, callback).status_code, 400)

    def test_browser_consent_finishes_on_source_before_registered_callback(self):
        _, challenge = self.a.pkce()
        resume = self.a.authorize_url(challenge)
        self.assertEqual(urlsplit(self.pair.get(self.a, resume).location).path, '/login')
        authorize = self.pair.start(self.a)
        self.pair.get(self.b, authorize)
        logged = self.pair.login(self.b)
        self.assertEqual(self.pair.get(self.b, logged.location).status_code, 200)
        data = {k: v[0] for k, v in parse_qs(urlsplit(authorize).query).items()}
        data.update(csrf=self.pair.csrf(self.b), decision='allow')
        headers = {'Accept': 'text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,image/apng,*/*;q=0.8,application/signed-exchange;v=b3;q=0.7'}
        response = self.b.client.post('/oauth2/authorize', base_url=self.b.settings.issuer,
                                      data=data, headers=headers)
        self.assertEqual(response.status_code, 200)
        body = response.get_data(as_text=True)
        callback = unescape(re.search(r'data-federation-return href="([^"]+)"', body).group(1))
        self.assertEqual(callback.split('?')[0], self.a.settings.issuer + '/federation/callback/peer')
        self.assertEqual(parse_qs(urlsplit(callback).query)['state'], [data['state']])
        self.assertIn('http-equiv="refresh"', body)
        self.assertEqual(response.headers['Cache-Control'], 'no-store')
        self.assertEqual(response.headers['Referrer-Policy'], 'no-referrer')
        self.assertNotIn('access_token', body)
        self.assertNotIn('*', response.headers['Content-Security-Policy'])
        # A fresh navigation still requires the original target browser and one-use state.
        self.assertEqual(self.a.app.test_client().get(callback, base_url=self.a.settings.issuer,
                                                     headers=headers).status_code, 400)
        response = self.a.client.get(callback, base_url=self.a.settings.issuer, headers=headers)
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.location, resume)
        self.assertEqual(self.pair.get(self.a, resume).status_code, 302)
        self.assertEqual(self.pair.get(self.a, callback).status_code, 400)

    def test_expired_state(self):
        callback = self.pair.source_callback(self.b, self.pair.start(self.a))
        self.a.clock.advance(601)
        self.assertEqual(self.pair.get(self.a, callback).status_code, 400)

    def test_unknown_provider_csrf_and_duplicate_state(self):
        self.assertEqual(self.pair.post(self.a, '/federation/start/peer', {}).status_code, 400)
        self.assertEqual(self.pair.post(self.a, '/federation/start/unknown', {'csrf':self.pair.csrf(self.a)}).status_code, 400)
        callback = self.pair.source_callback(self.b, self.pair.start(self.a))
        self.assertEqual(self.pair.get(self.a, callback + '&state=other').status_code, 400)

    def test_external_account_cannot_delegate(self):
        address, _ = self.pair.complete(self.a, self.b)
        # A valid, explicit client request with the federated session, even without prompt=login.
        url = self.pair.start(self.b)
        url = url.replace('&prompt=login', '')
        self.assertEqual(self.pair.get(self.a, url).status_code, 403)

    def test_state_encrypted_no_verifier_in_browser(self):
        url = self.pair.start(self.a)
        with self.a.engine.connect() as conn:
            row = conn.execute(select(transactions)).one()
        self.assertNotIn(b'verifier', row.payload)
        self.assertNotEqual(row.state_hash, parse_qs(urlsplit(url).query)['state'][0])
        with self.a.client.session_transaction(base_url=self.a.settings.issuer) as session:
            self.assertNotIn('verifier', str(dict(session)))

    def test_registration_disabled_and_existing_mapping_stable(self):
        first, _ = self.pair.complete(self.a, self.b)
        self.b.clock.advance(61)
        self.a.clock.advance(61)
        second, _ = self.pair.complete(self.a, self.b)
        self.assertEqual(first, second)
        store = FederationStore(self.a.engine, self.a.settings)
        provider = replace(self.a.federation.providers[0], allow_registration=False)
        self.assertEqual(store.provision(provider, self._subject(), int(self.a.clock())), first)
        with self.assertRaises(ValueError):
            store.provision(provider, 'another-subject', int(self.a.clock()))

    def _subject(self):
        with self.b.client.session_transaction(base_url=self.b.settings.issuer) as session:
            return session['address']

    def test_disabled_mapping_denies_login(self):
        first, _ = self.pair.complete(self.a, self.b)
        with self.a.engine.begin() as conn:
            conn.execute(update(schema.account).where(schema.account.c.address == first).values(status='disabled'))
        self.b.clock.advance(61)
        self.a.clock.advance(61)
        callback = self.pair.source_callback(self.b, self.pair.start(self.a))
        self.assertEqual(self.pair.get(self.a, callback).status_code, 403)

    def test_token_failure_consumes_transaction(self):
        callback = self.pair.source_callback(self.b, self.pair.start(self.a))
        with patch.object(federation, 'exchange', side_effect=TimeoutError()):
            self.assertEqual(self.pair.get(self.a, callback).status_code, 400)
        self.assertEqual(self.pair.get(self.a, callback).status_code, 400)

    def test_provider_removal_invalidates_identity_browser_session(self):
        self.pair.complete(self.a, self.b)
        with self.a.client.session_transaction(base_url=self.a.settings.issuer) as session:
            old = dict(session)
        self.a.federation = Federation()
        self.pair.rebuild(self.a)
        with self.a.client.session_transaction(base_url=self.a.settings.issuer) as session:
            session.update(old)
        self.assertEqual(self.pair.get(self.a, '/').location, '/login')

    def test_removed_provider_rejects_pending_local_code_and_userinfo_token(self):
        self.pair.complete(self.a, self.b)
        def authorize():
            verifier, challenge = self.a.pkce()
            response = self.pair.get(self.a, self.a.authorize_url(challenge))
            return parse_qs(urlsplit(response.location).query)['code'][0], verifier
        def exchange(code, verifier):
            return self.a.client.post('/oauth2/token', base_url=self.a.settings.issuer,
                headers={'Authorization':'Basic ' + base64.b64encode(b'mas:' + b's'*40).decode()},
                data={'grant_type':'authorization_code','code':code,'code_verifier':verifier,
                      'redirect_uri':self.a.settings.client.redirect_uris[0]})
        first_code, first_verifier = authorize()
        access_token = exchange(first_code, first_verifier).json['access_token']
        pending_code, pending_verifier = authorize()
        self.a.federation = Federation()
        self.pair.rebuild(self.a)
        self.assertEqual(exchange(pending_code, pending_verifier).json['error'], 'invalid_grant')
        response = self.a.client.get('/oauth2/userinfo', base_url=self.a.settings.issuer,
                                    headers={'Authorization':'Bearer ' + access_token})
        self.assertEqual(response.status_code, 401)

    def test_changed_trust_rejects_pending_transaction(self):
        url = self.pair.start(self.a)
        state = parse_qs(urlsplit(url).query)['state'][0]
        with self.a.client.session_transaction(base_url=self.a.settings.issuer) as session:
            binding = session['federation_binding']
        store = FederationStore(self.a.engine, self.a.settings)
        changed = replace(self.a.federation.providers[0], public_key=self.a.settings.signing_key.public_key())
        with self.assertRaises(ValueError):
            store.consume(changed, state, binding, int(self.a.clock()))

    def test_cancel_and_consent_csrf_issue_no_code(self):
        url = self.pair.start(self.a)
        self.pair.get(self.b, url)
        logged = self.pair.login(self.b)
        self.assertEqual(self.pair.get(self.b, logged.location).status_code, 200)
        data = {k: v[0] for k,v in parse_qs(urlsplit(url).query).items()}
        self.assertEqual(self.pair.post(self.b, '/oauth2/authorize', dict(data, decision='allow')).status_code, 400)
        response = self.pair.post(self.b, '/oauth2/authorize', dict(data, csrf=self.pair.csrf(self.b), decision='deny'))
        self.assertEqual(response.location, '/login')
        with self.b.engine.connect() as conn:
            self.assertEqual(conn.execute(select(schema.oauth_code.c.code_hash)).all(), [])

    def test_external_client_cannot_receive_email_scope(self):
        url = self.pair.start(self.a).replace('openid+profile', 'openid+profile+email')
        callback = self.pair.source_callback(self.b, url)
        state = parse_qs(urlsplit(url).query)['state'][0]
        with self.a.client.session_transaction(base_url=self.a.settings.issuer) as session:
            binding = session['federation_binding']
        tx = FederationStore(self.a.engine, self.a.settings).consume(self.a.federation.providers[0], state, binding, int(self.a.clock()))
        encoded = self.pair.exchange(self.a.federation.providers[0], parse_qs(urlsplit(callback).query)['code'][0], tx['verifier'], self.a.settings.issuer + '/federation/callback/peer')
        token = jwt.decode(encoded, RSAKey.import_key(self.b.settings.signing_key.public_key()), algorithms=['RS256'])
        self.assertNotIn('email', token.claims)

    def test_same_subject_different_issuer_is_separate(self):
        store = FederationStore(self.a.engine, self.a.settings)
        provider = self.a.federation.providers[0]
        first = store.provision(provider, 'subject', int(self.a.clock()))
        second = store.provision(replace(provider, issuer='https://third.example'), 'subject', int(self.a.clock()))
        self.assertNotEqual(first, second)

    def test_target_policy_cannot_be_bypassed(self):
        self.a.policy.requirements = replace(self.a.policy.requirements, require_real_name=True)
        callback = self.pair.source_callback(self.b, self.pair.start(self.a))
        self.assertEqual(self.pair.get(self.a, callback).status_code, 403)
        with self.a.engine.connect() as conn:
            self.assertEqual(conn.execute(select(links)).all(), [])


    def test_edition_must_explicitly_allow_trusted_login(self):
        self.a.policy.requirements = replace(self.a.policy.requirements, allow_trusted_node_login=False)
        callback = self.pair.source_callback(self.b, self.pair.start(self.a))
        self.assertEqual(self.pair.get(self.a, callback).status_code, 403)


    def test_missing_schema_fails_only_when_enabled(self):
        from sqlalchemy import create_engine
        from guduu_node_identity import install_schema as install_identity
        engine = create_engine('sqlite://')
        try:
            install_identity(engine)
            create_app(self.a.settings, engine, self.a.edition)
            with self.assertRaises(schema.SchemaError):
                create_app(self.a.settings, engine, self.a.edition, federation=self.a.federation)
        finally:
            engine.dispose()



class FederationRealTransportTests(unittest.TestCase):
    def test_two_nodes_over_real_loopback_http(self):
        with patch.dict(os.environ, {'AUTHLIB_INSECURE_TRANSPORT': '1'}):
            pair = Pair(live=True)
            try:
                first, _ = pair.complete(pair.a, pair.b)
                pair.a.clock.advance(61)
                pair.b.clock.advance(61)
                second, _ = pair.complete(pair.b, pair.a)
                self.assertNotEqual(first, second)
            finally:
                pair.close()


class TokenVerificationTests(unittest.TestCase):
    def setUp(self):
        self.key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        self.provider = Provider('peer', 'Peer', 'https://peer.example', 'client', SECRET, self.key.public_key())
        self.claims = dict(iss=self.provider.issuer, sub='subject', aud=['client'], iat=1000, exp=1300, auth_time=990, nonce='nonce')

    def encoded(self, changes=None, key=None):
        return jwt.encode({'alg':'RS256'}, dict(self.claims, **(changes or {})), RSAKey.import_key(key or self.key))

    def test_valid(self):
        self.assertEqual(federation.verify(self.provider, self.encoded(), 'nonce', 1000).subject, 'subject')

    def test_bound_session_reuse_keeps_token_freshness(self):
        old = self.encoded({'auth_time': 100})
        with self.assertRaises(ValueError):
            federation.verify(self.provider, old, 'nonce', 1000)
        self.assertEqual(federation.verify(self.provider, old, 'nonce', 1000, reuse_session=True).auth_time, 100)
        for changes in ({'auth_time': -1}, {'auth_time': 1031}, {'exp': 1000}, {'iat': 399}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                federation.verify(self.provider, self.encoded(changes), 'nonce', 1000, reuse_session=True)
        with self.assertRaises(ValueError):
            federation.verify(self.provider, self.encoded({'iat': 50000, 'exp': 50300, 'auth_time': 6000}), 'nonce', 50000, reuse_session=True)

    def test_invalid_claims(self):
        for changes in ({'iss':'https://evil.example'}, {'nonce':'wrong'}, {'aud':['client','other']}, {'azp':'other'}, {'exp':1000}, {'iat':2000}, {'auth_time':True}, {'sub':''}, {'sub':'a\n'}, {'nbf':1200}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                federation.verify(self.provider, self.encoded(changes), 'nonce', 1000)

    def test_wrong_key_and_unsigned(self):
        other = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        for token in (self.encoded(key=other), 'eyJhbGciOiJub25lIn0.e30.'):
            with self.assertRaises(Exception):
                federation.verify(self.provider, token, 'nonce', 1000)

class FederationConfigTests(unittest.TestCase):
    def setUp(self):
        import tempfile
        from pathlib import Path
        from cryptography.hazmat.primitives import serialization
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.settings = Harness().settings
        self.secret = self.write('client', SECRET.encode())
        self.public = self.write('public.pem', self.settings.signing_key.public_key().public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo))
        self.raw = {'providers':[dict(id='peer', name='Peer', issuer='https://peer.example', client_id='client', client_secret_path=self.secret, public_key_path=self.public, allow_registration=False)], 'clients':[]}

    def write(self, name, data):
        p = self.root/name
        p.write_bytes(data)
        p.chmod(0o600)
        return str(p)

    def load(self, raw=None):
        import json
        from guduu_node_identity.federation_config import load_federation
        return load_federation(self.write('config.json', json.dumps(raw if raw is not None else self.raw).encode()), self.settings)

    def test_default_and_valid_config(self):
        from guduu_node_identity.federation_config import load_federation
        self.assertEqual(load_federation(None, self.settings), Federation())
        self.assertFalse(self.load().providers[0].allow_registration)
        self.assertNotIn(SECRET, repr(self.load()))

    def test_invalid_origins_types_and_keys(self):
        from guduu_node_identity.settings import SettingsError
        for change in ({'issuer':'http://evil.example'}, {'issuer':'https://peer.example/path'}, {'issuer':self.settings.issuer}, {'issuer':'https://user:pass@peer.example'}, {'allow_registration':'true'}, {'client_id':'bad id'}, {'id':'../evil'}, {'public_key_path':self.secret}):
            with self.subTest(change=change), self.assertRaises(SettingsError):
                self.load(dict(self.raw, providers=[dict(self.raw['providers'][0], **change)]))

    def test_duplicates_and_extra_fields_rejected(self):
        from guduu_node_identity.settings import SettingsError
        for raw in (dict(self.raw, providers=self.raw['providers']*2), dict(self.raw, auto_trust=True), dict(self.raw, clients=[dict(client_id='mas',client_secret_path=self.secret,redirect_uri='https://peer.example/federation/callback/peer')])):
            with self.assertRaises(SettingsError):
                self.load(raw)

    def test_private_permissions_required(self):
        from guduu_node_identity.settings import SettingsError
        (self.root/'client').chmod(0o644)
        with self.assertRaises(SettingsError):
            self.load()

class FederationTransportTests(unittest.TestCase):
    def test_exchange_rejects_redirect_oversize_and_missing_token(self):
        from unittest.mock import MagicMock
        key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        provider = Provider('peer', 'Peer', 'https://peer.example', 'client', SECRET, key.public_key())
        for status, content in ((302, b'{}'), (200, b'x'*32769), (200, b'{"access_token":"not-an-id-token"}')):
            connection = MagicMock()
            response = connection.getresponse.return_value
            response.status = status
            response.getheader.return_value = 'application/json'
            response.read.return_value = content
            with self.subTest(status=status, size=len(content)), patch.object(federation.http.client, 'HTTPSConnection', return_value=connection) as factory:
                with self.assertRaises(ValueError):
                    federation.exchange(provider, 'code', 'verifier', 'https://target.example/federation/callback/peer')
                self.assertEqual(factory.call_count, 1)
                self.assertEqual(connection.request.call_args.args[:2], ('POST', '/oauth2/token'))
                connection.close.assert_called_once()


class FederationConcurrencyTests(unittest.TestCase):
    def test_same_subject_and_state_are_atomic(self):
        import tempfile
        from pathlib import Path
        from concurrent.futures import ThreadPoolExecutor
        from sqlalchemy import create_engine
        from helpers import make_settings
        with tempfile.TemporaryDirectory() as folder:
            engine = create_engine('sqlite:///' + str(Path(folder)/'identity.db'), connect_args={'timeout':10})
            try:
                schema.install_schema(engine)
                install_schema(engine)
                settings = make_settings()
                store = FederationStore(engine, settings)
                provider = Provider('peer', 'Peer', 'https://peer.example', 'client', SECRET, settings.signing_key.public_key(), True)
                with ThreadPoolExecutor(max_workers=4) as pool:
                    addresses = list(pool.map(lambda _: store.provision(provider, 'same-subject', 1000), range(4)))
                self.assertEqual(len(set(addresses)), 1)
                with engine.connect() as conn:
                    self.assertEqual(len(conn.execute(select(schema.account)).all()), 1)
                    self.assertEqual(len(conn.execute(select(schema.custodial_key)).all()), 1)
                state, _, _ = store.begin(provider, 'browser', 1000)
                def consume(_):
                    try:
                        store.consume(provider, state, 'browser', 1001)
                        return True
                    except ValueError:
                        return False
                with ThreadPoolExecutor(max_workers=4) as pool:
                    outcomes = list(pool.map(consume, range(4)))
                self.assertEqual(sum(outcomes), 1)
            finally:
                engine.dispose()
