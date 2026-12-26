# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
import importlib.util
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

spec = importlib.util.spec_from_file_location('private_doctor', Path(__file__).with_name('doctor.py'))
doctor = importlib.util.module_from_spec(spec)
spec.loader.exec_module(doctor)


class DoctorTests(unittest.TestCase):
    def test_missing_docker_is_actionable_without_creating_state(self):
        with tempfile.TemporaryDirectory() as root, patch.object(doctor, 'command', return_value=None):
            target = Path(root) / 'new'
            result = doctor.diagnose(str(target), 'private.example')
            self.assertFalse(result['ready'])
            self.assertFalse(target.exists())
            self.assertTrue(next(c for c in result['checks'] if c['check'] == 'docker')['remedy'])

    def test_invalid_domain_never_runs_commands(self):
        with patch.object(doctor, 'command') as run:
            for domain in ('-bad.example', 'foo.example/secret', 'foo.example\n', 'https://foo.example'):
                with self.assertRaises(ValueError):
                    doctor.diagnose('/tmp/new', domain, True)
            run.assert_not_called()

    def test_symlink_directory_does_not_read_private_files(self):
        with tempfile.TemporaryDirectory() as root, patch.object(doctor, 'command', return_value=None):
            target = Path(root) / 'link'
            target.symlink_to(root)
            with patch.object(Path, 'read_text', side_effect=AssertionError('must not read')):
                result = doctor.diagnose(str(target), 'private.example')
            self.assertEqual(next(c['status'] for c in result['checks'] if c['check'] == 'directory'), 'fail')

    def test_malformed_installation_and_symlink_smtp_are_rejected(self):
        with tempfile.TemporaryDirectory() as root, patch.object(doctor, 'command', return_value=None):
            state = Path(root)
            (state / 'installation.json').write_text('[]')
            os.chmod(state / 'installation.json', 0o600)
            (state / 'secrets').mkdir(mode=0o700)
            (state / 'secrets/smtp.json').symlink_to(state / 'installation.json')
            result = doctor.diagnose(root, 'private.example')
            checks = {c['check']: c['status'] for c in result['checks']}
            self.assertEqual(checks['installation'], 'fail')
            self.assertEqual(checks['smtp'], 'fail')

    def test_wrong_node_and_network_error_fail_without_echoing_error(self):
        with tempfile.TemporaryDirectory() as root, patch.object(doctor, 'command', return_value=None), \
                patch.object(doctor.socket, 'getaddrinfo', side_effect=OSError('secret resolver')), \
                patch.object(doctor, 'public_json', side_effect=[{'version': 1, 'origin': 'https://other.example'}, OSError('secret error'), {'issuer': 'https://private.example/'}, {'versions': []}]):
            result = doctor.diagnose(str(Path(root)/'new'), 'private.example', True)
            self.assertFalse(result['ready'])
            self.assertNotIn('secret', json.dumps(result))
            self.assertEqual(sum(c['status'] == 'fail' for c in result['checks'] if c['check'].startswith(('dns', 'https_'))), 5)

    def test_public_checks_match_identity_and_never_login(self):
        with tempfile.TemporaryDirectory() as root, patch.object(doctor, 'command', return_value=None), \
                patch.object(doctor.socket, 'getaddrinfo', return_value=[object()]), \
                patch.object(doctor, 'public_json', side_effect=[{'version': 1, **{k: 'https://private.example' for k in ('origin', 'homeserver', 'authorization_origin', 'identity_origin')}}, {'issuer': 'https://private.example'}, {'issuer': 'https://private.example/auth/'}, {'versions': ['v1.11']}]) as fetch:
            result = doctor.diagnose(str(Path(root)/'new'), 'private.example', True)
            self.assertTrue(all(c['status'] == 'pass' for c in result['checks'] if c['check'].startswith(('dns', 'https_'))))
            self.assertEqual(fetch.call_count, 4)

    def test_redirects_are_not_followed(self):
        self.assertIsNone(doctor.NoRedirect().redirect_request(None, None, 302, '', {}, 'https://other.example'))

    def test_timeout_and_command_errors_are_suppressed(self):
        with patch.object(doctor.subprocess, 'run', side_effect=doctor.subprocess.TimeoutExpired('docker', 20)):
            self.assertIsNone(doctor.command(['docker', 'info']))

    def test_runtime_requires_all_services_and_successful_initialization(self):
        expected = ['postgres', 'identity-schema', 'identity', 'mas', 'synapse', 'personal-install', 'personal-api', 'caddy']
        rows = [{'Service': name, 'State': 'exited' if name in ('identity-schema', 'personal-install') else 'running', 'ExitCode': 0, 'Health': ''} for name in expected]
        with tempfile.TemporaryDirectory() as root:
            state = Path(root)
            (state/'compose.json').write_text('{}')
            os.chmod(state/'compose.json', 0o600)
            def check(records):
                with patch.object(doctor, 'command', side_effect=lambda args: json.dumps(records) if 'ps' in args else None):
                    result = doctor.diagnose(root, 'private.example', runtime=True)
                    return next(c['status'] for c in result['checks'] if c['check'] == 'containers')
            self.assertEqual(check(rows), 'pass')
            self.assertEqual(check(rows[:-1]), 'fail')
            rows[1]['ExitCode'] = 1
            self.assertEqual(check(rows), 'fail')
            rows[1]['ExitCode'] = 0
            rows[0]['Health'] = 'unhealthy'
            self.assertEqual(check(rows), 'fail')


class ReachTests(unittest.TestCase):
    """How the internet could reach a home computer; advice only, never changes ready."""

    def run_reach(self, mine6=(), named6=(), local='192.168.1.20', named4=(), external=None, system='Linux', release='6.1'):
        with patch.object(doctor, 'stable_ipv6', return_value=list(mine6)), \
                patch.object(doctor, 'resolved', side_effect=lambda d, family: list(named6 if family == doctor.socket.AF_INET6 else named4)), \
                patch.object(doctor, 'source_address', return_value=local), \
                patch.object(doctor, 'gateway', return_value='192.168.1.1'), \
                patch.object(doctor, 'router_address', return_value=external), \
                patch.object(doctor.platform, 'system', return_value=system), \
                patch.object(doctor.platform, 'release', return_value=release):
            return {f['check']: f for f in doctor.reach('home.example', 8448)}

    def test_ipv6_on_the_domain_passes_and_names_the_port(self):
        found = self.run_reach(mine6=['2a01:4f8:1::5'], named6=['2a01:4f8:1::5'], external='1.2.3.4', named4=['1.2.3.4'])
        self.assertEqual(found['ipv6']['status'], 'pass')
        self.assertIn('TCP 8448', found['ipv6']['remedy'])
        self.assertEqual(found['ipv4']['status'], 'action')
        self.assertIn('to 192.168.1.20', found['ipv4']['remedy'])
        self.assertIn('https://home.example:8448', found['outside']['remedy'])

    def test_missing_records_say_which_address_to_use(self):
        found = self.run_reach(mine6=['2a01:4f8:1::5'], external='1.2.3.4', named4=['5.6.7.8'])
        self.assertEqual(found['ipv6']['status'], 'fail')
        self.assertIn('2a01:4f8:1::5', found['ipv6']['remedy'])
        self.assertEqual(found['ipv4']['status'], 'fail')
        self.assertIn('1.2.3.4', found['ipv4']['remedy'])

    def test_carrier_grade_nat_and_silent_router(self):
        found = self.run_reach(external='100.72.1.9')
        self.assertEqual((found['ipv6']['status'], found['ipv4']['status']), ('unavailable', 'fail'))
        self.assertIn('cannot work', found['ipv4']['remedy'])
        self.assertEqual(self.run_reach()['ipv4']['status'], 'unknown')

    def test_public_address_on_the_computer(self):
        self.assertEqual(self.run_reach(local='1.2.3.4', named4=['1.2.3.4'])['ipv4']['status'], 'pass')

    def test_wsl_and_mac_notes(self):
        self.assertIn('mirrored', self.run_reach(release='5.15.153.1-microsoft-standard-WSL2')['wsl']['remedy'])
        mac = self.run_reach(system='Darwin')
        self.assertIn('sleeps', mac['sleep']['remedy'])
        self.assertNotIn('wsl', mac)

    def test_router_reply_is_parsed_and_checked(self):
        class Socket:
            def __init__(self, *a): pass
            def __enter__(self): return self
            def __exit__(self, *a): return False
            def settimeout(self, t): pass
            def sendto(self, data, target): self.target = target; assert data == b'\x00\x00' and target == ('192.168.1.1', 5351)
            def recvfrom(self, n): return self.reply, ('192.168.1.1', 5351)
        Socket.reply = b'\x00\x80\x00\x00' + b'\x00\x00\x00\x01' + bytes([1, 2, 3, 4])
        with patch.object(doctor.socket, 'socket', Socket):
            self.assertEqual(doctor.router_address('192.168.1.1'), '1.2.3.4')
            Socket.reply = b'\x00\x80\x00\x03' + b'\x00' * 8
            self.assertIsNone(doctor.router_address('192.168.1.1'))
        self.assertIsNone(doctor.router_address(None))

    def test_reach_is_advice_and_federation_off_443_skips_delegation(self):
        with tempfile.TemporaryDirectory() as root, patch.object(doctor, 'command', return_value=None), \
                patch.object(doctor, 'reach', return_value=[{'check': 'outside'}]) as reach:
            result = doctor.diagnose(str(Path(root)/'new'), 'home.example', port=8448, reachability=True)
            reach.assert_called_once_with('home.example', 8448, None)
            self.assertEqual(result['reach'], [{'check': 'outside'}])
            self.assertNotIn('reach', doctor.diagnose(str(Path(root)/'new'), 'home.example'))
        names = [name for name, url, _ in doctor.federation_endpoints('home.example', 8448)]
        self.assertEqual(names, ['federation_version', 'federation_keys'])
        self.assertTrue(all(url.startswith('https://home.example:8448/') for _, url, _ in doctor.federation_endpoints('home.example', 8448)))
        self.assertEqual(len(doctor.federation_endpoints('home.example')), 3)

    def test_srv_route(self):
        with patch.object(doctor.shutil, 'which', return_value='/usr/bin/dig'), \
                patch.object(doctor, 'command', return_value='10 5 8443 home.example.\n'):
            self.assertTrue(doctor.srv_route('home.example', 8443))
            self.assertFalse(doctor.srv_route('home.example', 9000))
        with patch.object(doctor.shutil, 'which', return_value=None):
            self.assertIsNone(doctor.srv_route('home.example', 8443))


class MacTests(unittest.TestCase):
    def test_mac_installation_must_be_in_the_home_folder(self):
        with tempfile.TemporaryDirectory() as root, patch.object(doctor, 'command', return_value=None), \
                patch.object(doctor.platform, 'system', return_value='Darwin'):
            with patch.object(doctor.Path, 'home', return_value=Path(root)):
                inside = {c['check']: c['status'] for c in doctor.diagnose(str(Path(root)/'node'), 'home.example')['checks']}
            with patch.object(doctor.Path, 'home', return_value=Path(root)/'elsewhere'):
                outside = {c['check']: c['status'] for c in doctor.diagnose(str(Path(root)/'node'), 'home.example')['checks']}
        self.assertEqual((inside['mac_shared_folder'], outside['mac_shared_folder']), ('pass', 'fail'))


class PrivateNetworkTests(unittest.TestCase):
    """A home server inside a private network: only its members reach it."""

    def state(self, root, network):
        state = Path(root)
        for name, value in (('installation.json', {'version': 2, 'domain': 'home.example', 'network': network}), ('compose.json', {})):
            (state / name).write_text(json.dumps(value))
            os.chmod(state / name, 0o600)
        return state

    def checks(self, root, network, named, joined=None, local=False, runtime=False):
        rows = [{'Service': n, 'State': 'exited' if n in ('identity-schema', 'personal-install') else 'running', 'ExitCode': 0, 'Health': ''}
                for n in ('postgres', 'identity-schema', 'identity', 'mas', 'synapse', 'personal-install', 'personal-api', 'caddy')]
        self.state(root, network)
        with patch.object(doctor, 'command', side_effect=lambda args: json.dumps(rows) if 'ps' in args else None), \
                patch.object(doctor, 'resolved', return_value=named), patch.object(doctor, 'public_json', side_effect=OSError), \
                patch.object(doctor.socket, 'getaddrinfo', return_value=[1]), \
                patch.object(doctor.mesh, 'status', return_value=joined or {'joined': False, 'address': None}), \
                patch.object(doctor, 'local_address', return_value=local):
            result = doctor.diagnose(root, 'home.example', online=True, runtime=runtime, reachability=True)
        return {c['check']: c['status'] for c in result['checks']}, result

    def test_client_must_join_and_the_record_must_point_at_it(self):
        with tempfile.TemporaryDirectory() as root:
            checks, result = self.checks(root, {'server': 'https://mesh.example'}, ['100.64.0.4'],
                                         {'joined': True, 'address': '100.64.0.4'}, runtime=True)
            self.assertEqual((checks['mesh_joined'], checks['mesh_dns']), ('pass', 'pass'))
            # The client container is expected too; this list lacks it.
            self.assertEqual(checks['containers'], 'fail')
            self.assertEqual(result['reach'][0]['check'], 'mesh')
            self.assertFalse({'ipv6', 'ipv4', 'outside'} & {f['check'] for f in result['reach']})
            self.assertIn('https://mesh.example', result['reach'][0]['remedy'])
            self.assertTrue(any('servers outside it cannot federate' in x for x in result['limitations']))
        with tempfile.TemporaryDirectory() as root:
            checks, _ = self.checks(root, {'server': 'https://mesh.example'}, ['100.64.0.5'],
                                    {'joined': True, 'address': '100.64.0.4'}, runtime=True)
            self.assertEqual(checks['mesh_dns'], 'fail')
        with tempfile.TemporaryDirectory() as root:
            checks, _ = self.checks(root, {'server': 'https://mesh.example'}, ['203.0.113.4'], runtime=True)
            self.assertEqual((checks['mesh_joined'], checks['mesh_dns']), ('fail', 'fail'))

    def test_existing_network_must_hold_the_address(self):
        with tempfile.TemporaryDirectory() as root:
            checks, _ = self.checks(root, {'existing': True}, ['100.64.0.4'], local=True)
            self.assertEqual(checks['mesh_dns'], 'pass')
            self.assertNotIn('mesh_joined', checks)
        with tempfile.TemporaryDirectory() as root:
            checks, _ = self.checks(root, {'existing': True}, ['100.64.0.4'], local=False)
            self.assertEqual(checks['mesh_dns'], 'fail')

    def test_local_address(self):
        self.assertTrue(doctor.local_address('127.0.0.1'))
        self.assertFalse(doctor.local_address('100.127.255.254'))

    def test_numbers_error_explains_a_reinstalled_server(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / 'numbers-status.json'
            self.assertIsNone(doctor.numbers_error(path))
            path.write_text(json.dumps({'held': 0, 'used': 0, 'error': 'KEY_CHANGED'}))
            self.assertEqual(doctor.numbers_error(path), 'KEY_CHANGED')
            self.assertIn('installation directory', doctor.NUMBER_REMEDIES['KEY_CHANGED'])
            path.write_text('[]')
            self.assertIsNone(doctor.numbers_error(path))

    def test_numbers_ready_needs_free_numbers_and_no_error(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / 'numbers-status.json'
            self.assertFalse(doctor.numbers_ready(path))
            for status, ready in (({'held': 20, 'used': 3, 'error': None}, True),
                                  ({'held': 20, 'used': 20, 'error': None}, False),
                                  ({'held': 20, 'used': 3, 'error': 'SERVICE_UNREACHABLE'}, False),
                                  ({'held': 0, 'used': 0, 'error': 'NODE_KEY_UNVERIFIED'}, False)):
                path.write_text(json.dumps(status))
                self.assertEqual(doctor.numbers_ready(path), ready)
            path.write_text('not json')
            self.assertFalse(doctor.numbers_ready(path))

    def test_the_domain_and_port_come_from_the_installation(self):
        with tempfile.TemporaryDirectory() as root:
            self.assertEqual(doctor.installed_address(root, None, None), (None, 443))
            (Path(root) / 'installation.json').write_text(json.dumps({'version': 2, 'domain': 'home.example.com', 'port': 8448}))
            self.assertEqual(doctor.installed_address(root, None, None), ('home.example.com', 8448))
            self.assertEqual(doctor.installed_address(root, 'other.example.com', 443), ('other.example.com', 443))
            (Path(root) / 'installation.json').write_text('{"version": 1, "address": "192.168.1.20"}')
            self.assertEqual(doctor.installed_address(root, None, None), (None, 443))

    def test_orders_waiting_reads_the_last_check(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / 'numbers-status.json'
            self.assertEqual(doctor.orders_waiting(path), 0)
            for status, count in (({'held': 20, 'used': 3, 'error': None}, 0),
                                  ({'orders_waiting': 2}, 2), ({'orders_waiting': 'x'}, 0)):
                path.write_text(json.dumps(status))
                self.assertEqual(doctor.orders_waiting(path), count)
            path.write_text('[]')
            self.assertEqual(doctor.orders_waiting(path), 0)
