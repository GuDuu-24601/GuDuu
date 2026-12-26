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
    def test_setup_code_is_printed_for_the_app(self):
        done = type('Done', (), {'returncode': 0, 'stdout': 'noise\n{"code": "ABCDE-FGHJK", "link": "https://x.example/personal-ai/setup/start/t"}\n'})
        out = io.StringIO()
        with patch.object(setup.subprocess, 'run', return_value=done) as run, redirect_stdout(out):
            setup.print_setup_link(Path('/srv/node'))
        self.assertIn('import app; app.setup_code()', run.call_args[0][0])
        text = out.getvalue()
        self.assertIn('    ABCDE-FGHJK', text)
        self.assertIn('administrator', text)
        self.assertIn('https://x.example/personal-ai/setup/start/t', text)
        failed = type('Failed', (), {'returncode': 1, 'stdout': ''})
        out = io.StringIO()
        with patch.object(setup.subprocess, 'run', return_value=failed), redirect_stdout(out):
            setup.print_setup_link(Path('/srv/node'))
        self.assertIn('not available yet', out.getvalue())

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

    def test_home_line_port_and_dns_certificate(self):
        token = 'cf_' + 'A1b2' * 10
        with tempfile.TemporaryDirectory() as root:
            state = setup.generate(str(Path(root)/'node'), 'home.example', port=8448, dns='cloudflare', dns_token=token)
            node = 'https://home.example:8448'
            identity = json.loads((state/'identity.json').read_text())
            from guduu_node_identity.node_discovery import validate
            metadata = validate(identity['node_discovery'])
            self.assertEqual((metadata['origin'], identity['issuer'], identity['server_name']), (node, node, 'home.example'))
            homeserver = (state/'homeserver.yaml').read_text()
            self.assertIn('server_name: "home.example"', homeserver)
            self.assertIn(node + '/', homeserver)
            self.assertIn('public_base: ' + node + '/auth/', (state/'mas.yaml').read_text())
            caddy = (state/'Caddyfile').read_text()
            self.assertTrue(caddy.startswith('home.example:8448 {\n    tls {\n        dns cloudflare {env.GUDUU_DNS_TOKEN}\n    }\n'))
            self.assertIn('!= "' + node + '"', caddy)
            self.assertNotIn(token, caddy)
            services = json.loads((state/'compose.json').read_text())['services']
            self.assertEqual(services['caddy']['ports'], ['8448:8448'])
            self.assertEqual(services['caddy']['build'], {'context': str(state/'caddy-build')})
            self.assertEqual(services['caddy']['env_file'], [str(state/'secrets/dns.env')])
            self.assertNotIn(token, (state/'compose.json').read_text())
            self.assertEqual((state/'secrets/dns.env').read_text(), 'GUDUU_DNS_TOKEN=' + token + '\n')
            self.assertEqual((state/'secrets/dns.env').stat().st_mode & 0o777, 0o600)
            dockerfile = (state/'caddy-build/Dockerfile').read_text()
            self.assertIn('FROM ' + setup.personal.CADDY_BUILDER + ' AS builder', dockerfile)
            self.assertIn('xcaddy build --with github.com/caddy-dns/cloudflare@v0.2.4', dockerfile)
            self.assertIn('FROM ' + setup.CADDY + '\n', dockerfile)
            self.assertEqual(services['personal-api']['environment']['PERSONAL_AI_ORIGIN'], node)
            installation = json.loads((state/'installation.json').read_text())
            self.assertEqual((installation['port'], installation['dns'], installation['node']), (8448, 'cloudflare', node))

    def test_other_port_without_dns_keeps_port_80_for_the_certificate(self):
        with tempfile.TemporaryDirectory() as root:
            state = setup.generate(str(Path(root)/'node'), 'home.example', port=8443)
            services = json.loads((state/'compose.json').read_text())['services']
            self.assertEqual(services['caddy']['ports'], ['80:80', '8443:8443'])
            self.assertNotIn('build', services['caddy'])
            self.assertTrue((state/'Caddyfile').read_text().startswith('home.example:8443 {\n    header'))
            self.assertFalse((state/'caddy-build').exists())
            self.assertIn('_matrix-fed._tcp.home.example', setup.federation_route('home.example', 8443))
            self.assertIn('no extra DNS record', setup.federation_route('home.example', 8448))
            self.assertNotIn('port', json.loads((setup.generate(str(Path(root)/'plain'), 'home.example')/'installation.json').read_text()))

    def test_bad_ports_and_dns_settings_are_refused(self):
        with tempfile.TemporaryDirectory() as root:
            for kwargs in ({'port': 80}, {'port': 0}, {'port': 70000}, {'port': '8448'}, {'dns': 'cloudflare'},
                           {'dns_token': 'x' * 40}, {'dns': 'other', 'dns_token': 'x' * 40}):
                with self.assertRaises(ValueError):
                    setup.generate(str(Path(root)/'node'), 'home.example', **kwargs)
                self.assertFalse((Path(root)/'node').exists())
        for raw in (b'short', b'has space in it 1234567890', b'line\nbreak1234567890', b'"quoted-token-1234567"', 'x'.encode() * 600, None):
            with self.assertRaises(ValueError):
                setup.personal.dns_token(raw)
        self.assertEqual(setup.personal.dns_token(b'  abcDEF123_-abcDEF123\n'), 'abcDEF123_-abcDEF123')

    def test_ip_install_refuses_port_and_dns(self):
        base = {'port': 443, 'dns_provider': None, 'dns_token_file': None, 'federation': 'off', 'federate_with': [],
                'mesh_server': None, 'mesh_key_file': None, 'mesh_existing': False}
        for change in ({'port': 8448}, {'mesh_existing': True}, {'mesh_server': 'https://mesh.example'}):
            with self.assertRaises(SystemExit):
                setup.main_address(type('Args', (), {**base, **change})())

    def test_missing_compose_plugin_explains_the_mac_fix(self):
        with tempfile.TemporaryDirectory() as root, patch.object(setup.shutil, 'which', return_value='/usr/bin/docker'), \
                patch.object(setup.subprocess, 'run', return_value=type('R', (), {'returncode': 1})()):
            with self.assertRaises(SystemExit) as failure:
                setup.start(Path(root))
        self.assertIn('cliPluginsExtraDirs', str(failure.exception))


class PrivateNetworkTests(unittest.TestCase):
    TOKEN = 'cf_' + 'A1b2' * 10
    KEY = 'hskey-auth-' + 'Zx9_' * 10

    def test_network_client_joins_with_a_private_key(self):
        with tempfile.TemporaryDirectory() as root:
            state = setup.generate(str(Path(root)/'node'), 'home.example', dns='cloudflare', dns_token=self.TOKEN,
                                   network={'server': 'https://Mesh.Example/'}, network_key=self.KEY)
            services = json.loads((state/'compose.json').read_text())['services']
            client = services['mesh']
            self.assertEqual(client['image'], setup.mesh.IMAGE)
            self.assertRegex(client['image'], r'@sha256:[a-f0-9]{64}$')
            self.assertEqual(client['network_mode'], 'host')
            self.assertEqual(client['environment']['TS_EXTRA_ARGS'], '--login-server=https://mesh.example')
            self.assertEqual(client['environment']['TS_ACCEPT_DNS'], 'false')
            self.assertEqual(client['environment']['TS_HOSTNAME'], 'guduu-home')
            self.assertEqual(client['restart'], 'unless-stopped')
            self.assertNotIn(self.KEY, (state/'compose.json').read_text())
            self.assertEqual((state/'secrets/mesh.env').read_text(), 'TS_AUTHKEY=' + self.KEY + '\n')
            self.assertEqual((state/'secrets/mesh.env').stat().st_mode & 0o777, 0o600)
            self.assertEqual((state/'mesh').stat().st_mode & 0o777, 0o700)
            # Nothing outside the network can answer an HTTP challenge.
            self.assertEqual(services['caddy']['ports'], ['443:443'])
            homeserver = (state/'homeserver.yaml').read_text()
            self.assertIn('ip_range_whitelist: ["100.64.0.0/10", "fd7a:115c:a1e0::/48"]', homeserver)
            installation = json.loads((state/'installation.json').read_text())
            self.assertEqual(installation['network'], {'server': 'https://mesh.example'})

    def test_existing_network_adds_no_client(self):
        with tempfile.TemporaryDirectory() as root:
            state = setup.generate(str(Path(root)/'node'), 'home.example', port=8448, dns='cloudflare', dns_token=self.TOKEN,
                                   network={'existing': True})
            self.assertNotIn('mesh', json.loads((state/'compose.json').read_text())['services'])
            self.assertFalse((state/'secrets/mesh.env').exists())
            self.assertIn('ip_range_whitelist:', (state/'homeserver.yaml').read_text())
            self.assertEqual(json.loads((state/'installation.json').read_text())['network'], {'existing': True})

    def test_without_a_network_synapse_keeps_refusing_private_ranges(self):
        with tempfile.TemporaryDirectory() as root:
            state = setup.generate(str(Path(root)/'node'), 'home.example')
            self.assertNotIn('ip_range_whitelist', (state/'homeserver.yaml').read_text())
            self.assertNotIn('network', json.loads((state/'installation.json').read_text()))

    def test_bad_network_settings_are_refused(self):
        dns = {'dns': 'cloudflare', 'dns_token': self.TOKEN}
        with tempfile.TemporaryDirectory() as root:
            for kwargs in ({'network': {'existing': True}},
                           {**dns, 'network': {'server': 'https://mesh.example'}},
                           {**dns, 'network_key': self.KEY},
                           {**dns, 'network': {'existing': True}, 'network_key': self.KEY},
                           {**dns, 'network': {'server': 'http://mesh.example'}, 'network_key': self.KEY},
                           {**dns, 'network': {'server': 'https://mesh.example/path'}, 'network_key': self.KEY},
                           {**dns, 'network': {'server': 'https://user@mesh.example'}, 'network_key': self.KEY},
                           {**dns, 'network': {'server': 'https://mesh.example'}, 'network_key': 'bad key'},
                           {**dns, 'network': {'server': 'https://mesh.example', 'x': 1}, 'network_key': self.KEY}):
                with self.assertRaises(ValueError, msg=kwargs):
                    setup.generate(str(Path(root)/'node'), 'home.example', **kwargs)
                self.assertFalse((Path(root)/'node').exists())
        self.assertEqual(setup.mesh.server_url('https://mesh.example:8443'), 'https://mesh.example:8443')
        self.assertEqual(setup.mesh.server_url('https://mesh.example:443/'), 'https://mesh.example')

    def test_network_address_and_ranges(self):
        self.assertEqual(setup.mesh.address('100.64.0.7'), '100.64.0.7')
        self.assertEqual(setup.mesh.address('fd7a:115c:a1e0::5'), 'fd7a:115c:a1e0::5')
        for value in ('192.168.1.2', '100.128.0.1', '8.8.8.8', 'nope'):
            self.assertIsNone(setup.mesh.address(value))
        self.assertEqual(setup.mesh.hostname('my_home.example'), 'guduu-my-home')
        with self.assertRaises(ValueError):
            setup.mesh.homeserver('ip_range_whitelist: []\n')

    def test_status_reads_only_this_server(self):
        reply = json.dumps({'BackendState': 'Running', 'Self': {'TailscaleIPs': ['fd7a:115c:a1e0::3', '100.64.0.3']},
                            'Peer': {'x': {'HostName': 'friend'}}})
        with patch.object(setup.mesh.subprocess, 'run', return_value=type('R', (), {'returncode': 0, 'stdout': reply})()) as run:
            self.assertEqual(setup.mesh.status(Path('/x/compose.json')), {'joined': True, 'address': '100.64.0.3'})
        self.assertIn('--peers=false', run.call_args[0][0])
        with patch.object(setup.mesh.subprocess, 'run', side_effect=OSError):
            self.assertEqual(setup.mesh.status(Path('/x/compose.json')), {'joined': False, 'address': None})

    def test_after_start_it_names_the_record_to_add(self):
        with patch.object(setup.mesh, 'status', return_value={'joined': True, 'address': '100.64.0.9'}):
            self.assertIn('A record for home.example at 100.64.0.9', setup.network_address(Path('/x'), 'home.example', {'server': 'https://m.example'}))
        with patch.object(setup.mesh, 'status', return_value={'joined': False, 'address': None}), patch.object(setup.time, 'sleep'):
            self.assertIn('has not joined', setup.network_address(Path('/x'), 'home.example', {'server': 'https://m.example'}, wait=6))
        self.assertIn('tailscale ip -4', setup.network_address(Path('/x'), 'home.example', {'existing': True}))

    NUMBERS = {'service': 'https://Numbers.example.com/', 'authority': 'ab' * 32}

    def test_numbers_key_route_and_refill_service(self):
        with tempfile.TemporaryDirectory() as root:
            state = setup.generate(str(Path(root)/'node'), 'chat.private.example', numbers=self.NUMBERS)
            installation = json.loads((state/'installation.json').read_text())
            public = installation['numbers']
            from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
            raw = (state/'secrets/number_node.key').read_bytes()
            self.assertEqual(Ed25519PrivateKey.from_private_bytes(raw).public_key().public_bytes_raw().hex(), public)
            self.assertEqual((state/'secrets/number_node.key').stat().st_mode & 0o777, 0o600)
            caddy = (state/'Caddyfile').read_text()
            self.assertIn('handle /.well-known/guduu/number-key {', caddy)
            self.assertIn('respond `{"key":"%s"}` 200' % public, caddy)
            self.assertNotIn(raw.hex(), caddy)
            config = json.loads((state/'numbers.json').read_text())
            self.assertEqual(config, {'service': 'https://numbers.example.com', 'authority': 'ab' * 32,
                                      'node': 'chat.private.example', 'node_key_path': '/state/secrets/number_node.key',
                                      'database_url_path': '/state/secrets/identity_db.url',
                                      'status_path': '/state/numbers-status.json'})
            services = json.loads((state/'compose.json').read_text())['services']
            numbers = services['numbers']
            self.assertEqual(numbers['image'], services['identity']['image'])
            self.assertEqual(numbers['command'][-2:], ['--config', '/state/numbers.json'])
            self.assertEqual(numbers['depends_on'], {'identity-schema': {'condition': 'service_completed_successfully'}})
            self.assertEqual(numbers['restart'], 'unless-stopped')
            self.assertIs(numbers['init'], True)
            self.assertNotIn('ports', numbers)

    def test_without_number_service_nothing_is_added(self):
        with tempfile.TemporaryDirectory() as root:
            state = setup.generate(str(Path(root)/'node'), 'chat.private.example')
            self.assertNotIn('numbers', json.loads((state/'compose.json').read_text())['services'])
            self.assertNotIn('number-key', (state/'Caddyfile').read_text())
            self.assertFalse((state/'numbers.json').exists())
            self.assertNotIn('numbers', json.loads((state/'installation.json').read_text()))

    def test_domain_installs_use_guduus_number_service_by_default(self):
        self.assertEqual(setup.number_settings(setup.NUMBER_SERVICE, setup.NUMBER_AUTHORITY),
                         {'service': 'https://numbers.guduu.co',
                          'authority': '6a6a017482e0cdaadf1ebe7a2a22aef277f1a0a94da4637fe01dedffe7157013'})

    def test_bad_number_settings_are_refused(self):
        for service, authority in (('http://numbers.example.com', 'ab' * 32), ('https://numbers.example.com', 'AB' * 32),
                                   ('https://numbers.example.com/x?y', 'ab' * 32), ('https://numbers.example.com', None)):
            with self.assertRaises(ValueError):
                setup.number_settings(service, authority)
        self.assertIsNone(setup.number_settings(None, None))

    def test_private_network_install_prints_the_txt_record(self):
        with tempfile.TemporaryDirectory() as root:
            state = Path(root)/'node'
            token = Path(root)/'token'; token.write_text(self.TOKEN); token.chmod(0o600)
            with patch('sys.argv', ['setup.py', '--directory', str(state), '--domain', 'home.example', '--dns-provider', 'cloudflare',
                                    '--dns-token-file', str(token), '--mesh-existing',
                                    '--number-service', 'https://numbers.example.com', '--number-authority', 'ab' * 32]), \
                    redirect_stdout(io.StringIO()) as output:
                setup.main()
            public = json.loads((state/'installation.json').read_text())['numbers']
            self.assertIn('_guduu-number-key.home.example  TXT  "guduu-number-key=%s"' % public, output.getvalue())
