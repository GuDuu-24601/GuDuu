# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
import importlib.util
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

spec = importlib.util.spec_from_file_location('mesh_coordinator', Path(__file__).with_name('coordinator.py'))
coordinator = importlib.util.module_from_spec(spec)
spec.loader.exec_module(coordinator)


def reply(value, code=0):
    return type('R', (), {'returncode': code, 'stdout': json.dumps(value), 'stderr': 'denied\n'})()


class CoordinatorTests(unittest.TestCase):
    def test_generated_configuration_uses_no_outside_services(self):
        with tempfile.TemporaryDirectory() as root:
            state = coordinator.generate(str(Path(root) / 'c'), 'Mesh.Example')
            config = json.loads((state / 'config/config.yaml').read_text())
            self.assertEqual(config['server_url'], 'https://mesh.example')
            self.assertEqual(config['tls_letsencrypt_hostname'], 'mesh.example')
            # Its own relay only; no Tailscale relays, update checks or log upload.
            self.assertTrue(config['derp']['server']['enabled'])
            self.assertEqual(config['derp']['urls'], [])
            self.assertTrue(config['disable_check_updates'])
            self.assertFalse(config['logtail']['enabled'])
            # Members keep their own DNS.
            self.assertFalse(config['dns']['override_local_dns'])
            self.assertEqual(config['prefixes']['v4'], '100.64.0.0/10')
            service = json.loads((state / 'compose.json').read_text())['services']['headscale']
            self.assertRegex(service['image'], r'@sha256:[a-f0-9]{64}$')
            self.assertEqual(service['ports'], ['80:80', '443:443', '3478:3478/udp'])
            self.assertEqual(service['user'], f'{os.getuid()}:{os.getgid()}')
            self.assertEqual(service['tmpfs'], [f'/var/run/headscale:mode=0700,uid={os.getuid()},gid={os.getgid()}'])
            for name in ('', 'config', 'lib'):
                self.assertEqual((state / name).stat().st_mode & 0o777, 0o700)
            with self.assertRaises(ValueError):
                coordinator.generate(str(state), 'mesh.example')
        for bad in ('1.2.3.4', 'https://mesh.example', 'mesh', '-x.example'):
            with self.assertRaises(ValueError):
                coordinator.domain_name(bad)

    def test_key_is_written_privately_and_never_printed(self):
        calls = []

        def run(args, **kwargs):
            calls.append(args)
            if args[-4:-2] == ['users', 'list']:
                return reply([{'id': 3, 'name': 'bob'}])
            if 'users' in args:
                return reply([])
            if 'create' in args and 'users' not in args:
                return reply({'key': 'hskey-auth-secret-value-123'})
            return reply(None)

        with tempfile.TemporaryDirectory() as root, patch.object(coordinator.subprocess, 'run', side_effect=run):
            state = Path(root)
            target = state / 'key'
            coordinator.key_for(state, 'bob', str(target))
            self.assertEqual(target.read_text(), 'hskey-auth-secret-value-123\n')
            self.assertEqual(target.stat().st_mode & 0o777, 0o600)
            create = calls[-1]
            self.assertEqual(create[create.index('--user') + 1], '3')
            self.assertEqual(create[create.index('--expiration') + 1], '1h')
            with self.assertRaises(SystemExit):
                coordinator.key_for(state, 'bob', str(target))
            with self.assertRaises(SystemExit):
                coordinator.key_for(state, 'bob', 'relative')

    def test_new_member_is_created_and_refusals_are_short(self):
        answers = iter([reply([]), reply({'id': 9, 'name': 'ann'})])
        with patch.object(coordinator.subprocess, 'run', side_effect=lambda *a, **k: next(answers)):
            self.assertEqual(coordinator.user_id(Path('/x'), 'ann', True), 9)
        with patch.object(coordinator.subprocess, 'run', return_value=reply(None, 1)):
            with self.assertRaises(SystemExit) as failure:
                coordinator.status(Path('/x'))
        self.assertIn('denied', str(failure.exception))
        for bad in ('Bob Smith', '', '../x', 'a' * 70):
            with self.assertRaises(ValueError):
                coordinator.user_name(bad)

    def test_approve_checks_the_registration_key(self):
        with patch.object(coordinator.subprocess, 'run', return_value=reply(None)) as run:
            coordinator.approve(Path('/x'), 'AbC_123-xyz9', 'ann')
            args = run.call_args[0][0]
            self.assertEqual(args[args.index('--key') + 1], 'AbC_123-xyz9')
            self.assertEqual(args[args.index('--user') + 1], 'ann')
            with self.assertRaises(SystemExit):
                coordinator.approve(Path('/x'), 'bad key; rm', 'ann')

    def test_status_counts_only(self):
        answers = iter([reply([{'id': 1, 'online': True, 'name': 'phone'}, {'id': 2, 'online': False}]), reply([{'id': 1}])])
        with patch.object(coordinator.subprocess, 'run', side_effect=lambda *a, **k: next(answers)):
            self.assertEqual(coordinator.status(Path('/x')), {'members': 1, 'devices': 2, 'online': 1})


if __name__ == '__main__':
    unittest.main()
