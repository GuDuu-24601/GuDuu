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
