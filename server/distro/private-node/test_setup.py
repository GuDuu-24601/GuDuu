# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import io
from contextlib import redirect_stdout

spec = importlib.util.spec_from_file_location('private_setup', Path(__file__).with_name('setup.py'))
setup = importlib.util.module_from_spec(spec)
spec.loader.exec_module(setup)


class SetupTests(unittest.TestCase):
    def test_domain_node_is_one_address_with_public_certificates(self):
        with tempfile.TemporaryDirectory() as root:
            state = setup.generate(str(Path(root)/'node'), 'Chat.Private.Example')
            identity = json.loads((state/'identity.json').read_text())
            from guduu_node_identity.node_discovery import validate
            metadata = validate(identity['node_discovery'])
            node = 'https://chat.private.example'
            # Laid out like GuDuu's own service, so the App accepts it.
            for key in ('origin', 'homeserver', 'authorization_origin', 'identity_origin'):
                self.assertEqual(metadata[key], node)
            self.assertEqual(metadata['oauth_clients'], {node: setup.CLIENT})
            self.assertEqual(identity['issuer'], node)
            self.assertEqual(identity['server_name'], 'chat.private.example')
            self.assertEqual((identity['identity_login_path'], identity['identity_static_path']), ('/identity/login', '/identity-static'))
            self.assertEqual(identity['redirect_uris'], [node + '/auth/upstream/callback/' + setup.bootstrap.PROVIDER_ID])
            mas = (state/'mas.yaml').read_text()
            self.assertIn('public_base: ' + node + '/auth/', mas)
            self.assertIn('issuer: ' + node + '/auth/', mas)
            self.assertIn('prefix: /auth', mas)
            self.assertIn('issuer: ' + node + '\n', mas)
            self.assertNotIn('invalid', mas)
            homeserver = (state/'homeserver.yaml').read_text()
            self.assertIn('server_name: "chat.private.example"', homeserver)
            self.assertIn('endpoint: http://mas:8080/auth/', homeserver)
            caddy = (state/'Caddyfile').read_text()
            self.assertTrue(caddy.startswith('chat.private.example {\n'))
            self.assertNotIn('tls ', caddy)
            self.assertNotIn('auto_https', caddy)
            self.assertIn('handle /auth/* {', caddy)
            self.assertIn('reverse_proxy personal-api:8095', caddy)
            self.assertIn('header Referrer-Policy strict-origin', caddy)
            self.assertNotIn('{{', caddy)
            self.assertFalse((state/'tls').exists())
            compose = json.loads((state/'compose.json').read_text())
            services = compose['services']
            self.assertEqual(services['caddy']['ports'], ['80:80','443:443'])
            self.assertNotIn('web-build', services)
            for name in ('identity', 'identity-schema', 'mas', 'synapse', 'personal-api', 'personal-install'):
                self.assertIn('chat.private.example:host-gateway', services[name]['extra_hosts'])
                self.assertNotIn('SSL_CERT_FILE', json.dumps(services[name]))
            self.assertIn('-h 127.0.0.1', services['postgres']['healthcheck']['test'][1])
            for name, service in services.items():
                if name != 'caddy':
                    self.assertNotIn('ports', service)
                if 'build' not in service and name not in ('identity', 'personal-api', 'federation-agent'):
                    self.assertIn('@sha256:', service['image'])
            personal = services['personal-api']['environment']
            self.assertEqual((personal['PERSONAL_NODE_MODE'], personal['PERSONAL_AI_ORIGIN'], personal['PERSONAL_AI_SERVER']),
                             ('selfhost', node, 'chat.private.example'))
            self.assertEqual((state/'secrets/identity_master.key').stat().st_mode & 0o777, 0o600)
            self.assertNotIn('AUTHLIB_INSECURE_TRANSPORT', json.dumps(compose))
            installation = json.loads((state/'installation.json').read_text())
            self.assertEqual((installation['version'], installation['domain']), (2, 'chat.private.example'))
            with self.assertRaises(ValueError):
                setup.generate(str(state), 'chat.private.example')

    def test_invalid_domains_leave_no_state(self):
        with tempfile.TemporaryDirectory() as root:
            state = Path(root)/'node'
            for domain in ('bad\n.example', 'https://private.example', 'private.example/path', 'localhost', '192.168.1.20x', ''):
                with self.assertRaises(ValueError):
                    setup.generate(str(state), domain)
                self.assertFalse(state.exists())

    def test_start_stops_before_launch_when_preflight_fails(self):
        with tempfile.TemporaryDirectory() as root:
            state = setup.generate(str(Path(root)/'node'), 'private.example')
            with patch('sys.argv', ['setup.py', '--directory', str(state), '--domain', 'private.example', '--start']), \
                    patch('subprocess.run', side_effect=FileNotFoundError('docker missing')) as run, \
                    redirect_stdout(io.StringIO()) as output:
                with self.assertRaises(SystemExit) as caught:
                    setup.main()
            self.assertIn('Preflight checks failed', str(caught.exception))
            self.assertNotIn('docker missing', output.getvalue())
            self.assertIn('cannot be changed', output.getvalue())
            self.assertTrue(all('up' not in call.args[0] for call in run.call_args_list))

    def test_old_layout_installation_is_not_started(self):
        with tempfile.TemporaryDirectory() as root:
            state = Path(root)/'node'
            state.mkdir(mode=0o700)
            (state/'installation.json').write_text(json.dumps({'version': 1, 'domain': 'private.example'}))
            with patch('sys.argv', ['setup.py', '--directory', str(state), '--domain', 'private.example', '--start']), \
                    patch('subprocess.run') as run, redirect_stdout(io.StringIO()):
                with self.assertRaises(SystemExit) as caught:
                    setup.main()
            self.assertIn('does not match', str(caught.exception))
            run.assert_not_called()

    def test_nodes_have_separate_images_and_local_authentication_origin(self):
        with tempfile.TemporaryDirectory() as root:
            first = setup.generate(str(Path(root)/'one'), 'one.example')
            second = setup.generate(str(Path(root)/'two'), 'two.example')
            a = json.loads((first/'compose.json').read_text())['services']
            b = json.loads((second/'compose.json').read_text())['services']
            for service in ('identity', 'mas'):
                self.assertNotEqual(a[service]['image'], b[service]['image'])
            self.assertEqual(a['mas']['build']['context'], str(first/'mas-build'))
            self.assertEqual(a['mas']['build']['args']['GUDUU_IDENTITY_ORIGIN'], 'https://one.example')

    def test_failed_source_preparation_does_not_leave_reusable_context(self):
        with tempfile.TemporaryDirectory() as root:
            state = Path(root)
            def failed(args, **kwargs):
                output = Path(args[args.index('--output')+1])
                output.mkdir()
                (output/'partial').write_text('incomplete')
                raise setup.subprocess.CalledProcessError(1, args)
            with patch.object(setup.subprocess, 'run', side_effect=failed):
                with self.assertRaises(setup.subprocess.CalledProcessError):
                    setup.prepare_mas(state)
            self.assertFalse((state/'mas-build').exists())
            self.assertEqual(list(state.iterdir()), [])

    def test_reused_source_archive_must_match_immutable_digest(self):
        with tempfile.TemporaryDirectory() as root:
            state = Path(root)
            legal = state/'mas-build/_legal'
            legal.mkdir(parents=True)
            archive = b'archive fixture'
            digest = setup.hashlib.sha256(archive).hexdigest()
            filename = 'source-' + digest + '.tar.gz'
            (legal/'source.json').write_text(json.dumps({'sha256': digest, 'file': filename}))
            (legal/filename).write_bytes(archive)
            with patch.object(setup.subprocess, 'run') as run:
                setup.prepare_mas(state)
                run.assert_not_called()
            (legal/filename).write_bytes(b'changed')
            with self.assertRaises(ValueError):
                setup.prepare_mas(state)


class AddressNodeTests(unittest.TestCase):
    """IP-only self-hosted node with its own certificate authority and the personal service."""

    def test_ip_node_bundle(self):
        from cryptography import x509
        from cryptography.hazmat.primitives import serialization
        import ipaddress
        with tempfile.TemporaryDirectory() as root:
            state, fingerprint = setup.generate_address(str(Path(root)/'node'), '192.168.1.20')
            ca = x509.load_pem_x509_certificate((state/'tls/ca.pem').read_bytes())
            self.assertEqual(fingerprint, setup.personal.fingerprint(ca))
            self.assertRegex(fingerprint, r'^([0-9A-F]{2}:){31}[0-9A-F]{2}$')
            leaf = x509.load_pem_x509_certificates((state/'tls/server.pem').read_bytes())[0]
            leaf.verify_directly_issued_by(ca)
            self.assertEqual(leaf.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
                             .get_values_for_type(x509.IPAddress), [ipaddress.ip_address('192.168.1.20')])
            self.assertLessEqual((leaf.not_valid_after_utc - leaf.not_valid_before_utc).days, 825)
            self.assertFalse(any(p.name.startswith('ca') and p.suffix == '.key' for p in (state/'tls').iterdir()))
            self.assertEqual((state/'tls/server.key').stat().st_mode & 0o777, 0o600)
            self.assertTrue((state/'tls/ca-bundle.crt').read_bytes().endswith((state/'tls/ca.pem').read_bytes()))
            compose = json.loads((state/'compose.json').read_text())['services']
            self.assertEqual(compose['caddy']['ports'], ['443:443'])
            for name in ('identity', 'mas', 'synapse', 'personal-api', 'personal-install'):
                self.assertIn(str(state/'tls/ca-bundle.crt') + ':/etc/ssl/certs/ca-certificates.crt:ro', compose[name]['volumes'])
            personal = compose['personal-api']['environment']
            self.assertEqual((personal['PERSONAL_NODE_MODE'], personal['PERSONAL_AI_ORIGIN'], personal['PERSONAL_AI_SERVER']),
                             ('selfhost', 'https://192.168.1.20', '192.168.1.20'))
            self.assertNotIn('PERSONAL_WEEKLY_USAGE', json.dumps(compose))
            self.assertEqual(len((state/'personal/key').read_bytes()), 32)
            self.assertEqual((state/'pg-init').stat().st_mode & 0o777, 0o755)
            self.assertEqual((state/'personal/key').stat().st_mode & 0o777, 0o600)
            caddy = (state/'Caddyfile').read_text()
            self.assertIn('default_sni 192.168.1.20', caddy)
            self.assertIn('reverse_proxy personal-api:8095', caddy)
            self.assertNotIn('{{', caddy)
            mas = (state/'mas.yaml').read_text()
            # Laid out like GuDuu's own service: authentication under /auth/, identity at the root.
            self.assertIn('public_base: https://192.168.1.20/auth/', mas)
            self.assertIn('issuer: https://192.168.1.20/auth/', mas)
            self.assertIn('prefix: /auth', mas)
            self.assertIn('issuer: https://192.168.1.20\n', mas)
            self.assertIn('handle /auth/* {', caddy)
            self.assertIn('reverse_proxy identity:8090', caddy)
            self.assertNotIn(':8443', caddy)
            self.assertIn('endpoint: http://mas:8080/auth/', (state/'homeserver.yaml').read_text())
            self.assertNotIn('invalid', mas)
            identity = json.loads((state/'identity.json').read_text())
            self.assertEqual(identity['issuer'], 'https://192.168.1.20')
            self.assertEqual(identity['redirect_uris'], ['https://192.168.1.20/auth/upstream/callback/' + setup.bootstrap.PROVIDER_ID])
            self.assertEqual(identity['node_discovery']['identity_origin'], 'https://192.168.1.20')
            self.assertEqual(identity['node_discovery']['oauth_clients'], {'https://192.168.1.20': setup.CLIENT})
            installation = json.loads((state/'installation.json').read_text())
            self.assertEqual((installation['address'], installation['fingerprint']), ('192.168.1.20', fingerprint))

    def test_addresses_and_existing_directories_are_refused(self):
        with tempfile.TemporaryDirectory() as root:
            for value in ('node.example', '::1', '127.0.0.1', '0.0.0.0', '192.168.1.20\n'):
                with self.assertRaises(ValueError):
                    setup.generate_address(str(Path(root)/'node'), value)
                self.assertFalse((Path(root)/'node').exists())
            state, _ = setup.generate_address(str(Path(root)/'node'), '10.0.0.5')
            with self.assertRaises(ValueError):
                setup.generate_address(str(state), '10.0.0.5')
