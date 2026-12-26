# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
import asyncio
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch

HERE = Path(__file__).parent


def load(name, file):
    spec = importlib.util.spec_from_file_location(name, HERE / file)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


guard = load('private_guard', 'guduu_federation_guard.py')
federation = load('private_federation', 'federation.py')
setup = load('private_setup_federation', 'setup.py')
doctor = load('private_doctor_federation', 'doctor.py')


class Api:
    server_name = 'home.example'

    def __init__(self, create=None):
        self.create, self.callbacks = create, {}

    def register_spam_checker_callbacks(self, **callbacks):
        self.callbacks = callbacks

    async def get_room_state(self, room_id, types):
        return {} if self.create is None else {('m.room.create', ''): SimpleNamespace(content=self.create)}


def run(coroutine):
    return asyncio.run(coroutine)


def make(mode, blocked=(), create=None):
    api = Api(create)
    return guard.FederationGuard(guard.FederationGuard.parse_config({'mode': mode, 'blocked': list(blocked)}), api), api


EXTERNAL = {'creation_content': {'m.federate': True, 'co.guduu.kind': 'external.v1'}, 'preset': 'private_chat'}


class GuardTests(unittest.TestCase):
    def test_registers_all_callbacks(self):
        _, api = make('open')
        self.assertEqual(set(api.callbacks), {'user_may_create_room', 'user_may_invite', 'federated_user_may_invite', 'check_event_for_spam'})

    def test_only_external_conversations_federate(self):
        checker, _ = make('open')
        self.assertEqual(run(checker.user_may_create_room('@a:home.example', {'creation_content': {'m.federate': False, 'co.guduu.kind': 'personal'}})), guard.NOT_SPAM)
        self.assertEqual(run(checker.user_may_create_room('@a:home.example', EXTERNAL)), guard.NOT_SPAM)
        for config in ({}, {'creation_content': {'co.guduu.kind': 'personal'}},
                       {**EXTERNAL, 'preset': 'public_chat'}, {**EXTERNAL, 'visibility': 'public'},
                       {**EXTERNAL, 'room_alias_name': 'lobby'},
                       {**EXTERNAL, 'initial_state': [{'type': 'm.room.join_rules', 'content': {'join_rule': 'public'}}]}):
            self.assertEqual(run(checker.user_may_create_room('@a:home.example', config)), guard.FORBIDDEN, config)

    def test_off_keeps_room_creation_unchanged(self):
        checker, _ = make('off')
        self.assertEqual(run(checker.user_may_create_room('@a:home.example', {})), guard.NOT_SPAM)

    def test_remote_invites_only_into_external_conversations(self):
        checker, _ = make('open', create={'m.federate': True, 'co.guduu.kind': 'external.v1'})
        self.assertEqual(run(checker.user_may_invite('@a:home.example', '@b:other.example', '!r')), guard.NOT_SPAM)
        self.assertEqual(run(checker.user_may_invite('@a:home.example', '@c:home.example', '!r')), guard.NOT_SPAM)
        for create in ({'m.federate': False, 'co.guduu.kind': 'external.v1'}, {'co.guduu.kind': 'personal'}, None):
            checker, _ = make('open', create=create)
            self.assertEqual(run(checker.user_may_invite('@a:home.example', '@b:other.example', '!r')), guard.FORBIDDEN)
        checker, _ = make('off', create={'m.federate': True, 'co.guduu.kind': 'external.v1'})
        self.assertEqual(run(checker.user_may_invite('@a:home.example', '@b:other.example', '!r')), guard.FORBIDDEN)

    def test_blocked_servers(self):
        checker, _ = make('open', ['spam.example'], create={'co.guduu.kind': 'external.v1'})
        self.assertEqual(run(checker.user_may_invite('@a:home.example', '@b:spam.example', '!r')), guard.FORBIDDEN)
        self.assertEqual(run(checker.federated_user_may_invite(SimpleNamespace(sender='@x:spam.example'))), guard.FORBIDDEN)
        self.assertEqual(run(checker.check_event_for_spam(SimpleNamespace(sender='@x:SPAM.example'))), guard.FORBIDDEN)
        self.assertEqual(run(checker.check_event_for_spam(SimpleNamespace(sender='@x:friend.example'))), guard.NOT_SPAM)
        self.assertEqual(run(checker.federated_user_may_invite(SimpleNamespace(sender='@x:friend.example'))), guard.NOT_SPAM)

    def test_invalid_configuration(self):
        for config in ({'mode': 'on', 'blocked': []}, {'mode': 'open'}, {'mode': 'open', 'blocked': ['bad host']},
                       {'mode': 'open', 'blocked': [], 'extra': 1}):
            with self.assertRaises(ValueError):
                guard.FederationGuard.parse_config(config)


class SettingsTests(unittest.TestCase):
    def test_settings_validate(self):
        self.assertEqual(federation.settings('off')['mode'], 'off')
        self.assertEqual(federation.settings('allowlist', ['Partner.Example.'])['servers'], ['partner.example'])
        for args in (('maybe',), ('allowlist',), ('open', ['a.example']), ('open', [], ['bad host']),
                     ('open', [], ['home.example'], 'home.example')):
            with self.assertRaises(ValueError):
                federation.settings(*args)

    def test_homeserver_block_is_replaced(self):
        base = 'listeners:\n  - port: 8008\n    resources:\n      - names: [client]\n        compress: false\n'
        text = federation.homeserver(base, federation.settings('open', [], ['spam.example']))
        self.assertIn('names: [client, federation]', text)
        self.assertIn('serve_server_wellknown: true', text)
        self.assertNotIn('federation_domain_whitelist', text)
        self.assertIn('"blocked": ["spam.example"]', text)
        text = federation.homeserver(text, federation.settings('off'))
        self.assertIn('names: [client]\n', text)
        self.assertIn('federation_domain_whitelist: []', text)
        self.assertIn('serve_server_wellknown: false', text)
        # A domain install keeps its delegation while off, so peers never fall back to 8448.
        self.assertIn('serve_server_wellknown: true', federation.homeserver(text, federation.settings('off'), True))
        self.assertEqual(text.count('modules:'), 1)
        text = federation.homeserver(text, federation.settings('allowlist', ['partner.example']))
        self.assertIn('federation_domain_whitelist: ["partner.example"]', text)
        with self.assertRaises(ValueError):
            federation.homeserver(base + 'modules: []\n', federation.settings('off'))


class InstallerTests(unittest.TestCase):
    def test_domain_install_is_off_by_default(self):
        with tempfile.TemporaryDirectory() as root:
            state = setup.generate(str(Path(root) / 'node'), 'chat.example')
            self.assertEqual(json.loads((state / 'federation.json').read_text())['mode'], 'off')
            homeserver = (state / 'homeserver.yaml').read_text()
            self.assertIn('names: [client]\n', homeserver)
            self.assertIn('federation_domain_whitelist: []', homeserver)
            self.assertIn('serve_server_wellknown: true', homeserver)
            self.assertIn('guduu_federation_guard.FederationGuard', homeserver)
            self.assertTrue((state / 'modules/guduu_federation_guard.py').is_file())
            compose = json.loads((state / 'compose.json').read_text())['services']
            self.assertEqual(compose['synapse']['environment']['PYTHONPATH'], '/state/modules')
            self.assertIn('/.well-known/matrix/server', (state / 'Caddyfile').read_text())

    def test_domain_install_with_open_federation(self):
        with tempfile.TemporaryDirectory() as root:
            state = setup.generate(str(Path(root) / 'node'), 'chat.example', 'open')
            homeserver = (state / 'homeserver.yaml').read_text()
            self.assertIn('names: [client, federation]', homeserver)
            self.assertIn('server_name: "chat.example"', homeserver)

    def test_ip_install_cannot_federate(self):
        with tempfile.TemporaryDirectory() as root:
            state, _ = setup.generate_address(str(Path(root) / 'node'), '192.168.1.20')
            self.assertEqual(json.loads((state / 'federation.json').read_text())['mode'], 'off')
            self.assertIn('serve_server_wellknown: false', (state / 'homeserver.yaml').read_text())
            with patch('sys.argv', ['setup.py', '--directory', str(Path(root) / 'other'), '--address', '192.168.1.20', '--federation', 'open']):
                with self.assertRaises(SystemExit) as caught:
                    setup.main()
            self.assertIn('cannot federate', str(caught.exception))
            self.assertFalse((Path(root) / 'other').exists())
            with patch('sys.argv', ['federation.py', '--directory', str(state), '--mode', 'open']):
                with self.assertRaises(SystemExit) as caught:
                    federation.main()
            self.assertIn('cannot federate', str(caught.exception))

    def test_command_changes_mode_and_keeps_blocks(self):
        with tempfile.TemporaryDirectory() as root:
            state = setup.generate(str(Path(root) / 'node'), 'chat.example')
            for argv in (['--mode', 'open', '--block', 'spam.example'], ['--mode', 'allowlist', '--server', 'partner.example']):
                with patch('sys.argv', ['federation.py', '--directory', str(state), *argv]), patch('builtins.print'):
                    federation.main()
            saved = json.loads((state / 'federation.json').read_text())
            self.assertEqual((saved['mode'], saved['servers'], saved['blocked']), ('allowlist', ['partner.example'], ['spam.example']))
            with patch('sys.argv', ['federation.py', '--directory', str(state), '--mode', 'open', '--clear-blocked']), patch('builtins.print'):
                federation.main()
            self.assertEqual(json.loads((state / 'federation.json').read_text())['blocked'], [])
            self.assertEqual((state / 'homeserver.yaml').read_text().count('# BEGIN GuDuu federation'), 1)


runner = load('private_synapse_runner', 'synapse_runner.py')


class PageSwitchTests(unittest.TestCase):
    def test_helper_applies_and_refuses_requests(self):
        with tempfile.TemporaryDirectory() as root:
            state = setup.generate(str(Path(root) / 'node'), 'chat.example')
            compose = json.loads((state / 'compose.json').read_text())['services']
            agent, api = compose['federation-agent'], compose['personal-api']
            self.assertEqual(agent['network_mode'], 'none')
            self.assertIn('--agent', agent['command'])
            self.assertIn(str(state / federation.REQUESTS) + ':/federation', api['volumes'])
            self.assertNotIn(str(state / federation.REQUESTS) + ':/federation', compose['personal-install']['volumes'])
            self.assertEqual(compose['synapse']['entrypoint'], ['python', '/state/modules/synapse_runner.py'])
            for name in federation.HELPERS:
                self.assertTrue((state / 'modules' / name).is_file())
            folder = state / federation.REQUESTS
            status = lambda: json.loads((folder / 'status.json').read_text())
            self.assertEqual((status()['available'], status()['mode']), (True, 'off'))
            (folder / 'request.json').write_text(json.dumps({'mode': 'allowlist', 'servers': ['Partner.Example'], 'blocked': []}))
            federation.agent(str(state), once=True)
            self.assertFalse((folder / 'request.json').exists())
            self.assertEqual((status()['mode'], status()['servers']), ('allowlist', ['partner.example']))
            self.assertIn('names: [client, federation]', (state / 'homeserver.yaml').read_text())
            for bad in ({'mode': 'open', 'servers': ['x.example']}, {'mode': 'allowlist', 'servers': ['chat.example']}, ['open'], 'nonsense'):
                (folder / 'request.json').write_text(json.dumps(bad) if bad != 'nonsense' else bad)
                federation.agent(str(state), once=True)
                self.assertIn('error', status())
                if bad == {'mode': 'allowlist', 'servers': ['chat.example']}:
                    self.assertIn('cannot be listed', status()['error'])
                self.assertEqual(json.loads((state / 'federation.json').read_text())['mode'], 'allowlist')
            (folder / 'request.json').write_text(json.dumps({'mode': 'off'}))
            federation.agent(str(state), once=True)
            self.assertEqual(status()['mode'], 'off')
            self.assertNotIn('error', status())
            self.assertIn('names: [client]', (state / 'homeserver.yaml').read_text())

    def test_status_says_whether_the_server_is_in_a_private_network(self):
        token = 'cf_' + 'A1b2' * 10
        with tempfile.TemporaryDirectory() as root:
            plain = setup.generate(str(Path(root) / 'plain'), 'chat.example')
            mesh = setup.generate(str(Path(root) / 'mesh'), 'home.example', 'allowlist', ['friend.example'],
                                  dns='cloudflare', dns_token=token, network={'existing': True})
            for state, expected in ((plain, False), (mesh, True)):
                federation.agent(str(state), once=True)
                self.assertIs(json.loads((state / federation.REQUESTS / 'status.json').read_text())['private_network'], expected)
            self.assertFalse(federation.private_network(Path(root) / 'missing'))

    def test_ip_install_has_no_helper(self):
        with tempfile.TemporaryDirectory() as root:
            state, _ = setup.generate_address(str(Path(root) / 'node'), '192.168.1.20')
            compose = json.loads((state / 'compose.json').read_text())['services']
            self.assertNotIn('federation-agent', compose)
            folder = state / federation.REQUESTS
            self.assertFalse(json.loads((folder / 'status.json').read_text())['available'])
            (folder / 'request.json').write_text(json.dumps({'mode': 'open'}))
            federation.agent(str(state), once=True)
            self.assertEqual(json.loads((state / 'federation.json').read_text())['mode'], 'off')
            self.assertIn('IP-only', json.loads((folder / 'status.json').read_text())['error'])

    def test_runner_restarts_synapse_when_its_configuration_changes(self):
        with tempfile.TemporaryDirectory() as root:
            config = Path(root) / 'homeserver.yaml'
            config.write_text('a')

            class Child:
                code = None
                def poll(self): return self.code
                def terminate(self): self.code = 0
                def wait(self, timeout=None): return self.code
                def send_signal(self, number): pass
            child = Child()
            ticks = iter(['a', 'a', 'b'])
            with patch.object(runner, 'CONFIG', str(config)), patch('signal.signal'):
                result = runner.run(popen=lambda argv: child, sleep=lambda _: config.write_text(next(ticks)))
            self.assertEqual((result, child.code), (0, 0))
            child = Child()
            child.code = None
            def finish(_):
                child.code = 3
            with patch.object(runner, 'CONFIG', str(config)), patch('signal.signal'):
                self.assertEqual(runner.run(popen=lambda argv: child, sleep=finish), 3)


class DoctorTests(unittest.TestCase):
    def test_federation_endpoints_checked_only_when_on(self):
        with tempfile.TemporaryDirectory() as root:
            state = Path(root)
            (state / 'federation.json').write_text(json.dumps({'mode': 'open'}))
            (state / 'federation.json').chmod(0o600)
            node = 'https://chat.example'
            replies = [{'version': 1, **{k: node for k in ('origin', 'homeserver', 'authorization_origin', 'identity_origin')}},
                       {'issuer': node}, {'issuer': node + '/auth/'}, {'versions': ['v1.11']},
                       {'m.server': 'chat.example:443'}, {'server': {'name': 'Synapse'}},
                       {'server_name': 'chat.example', 'verify_keys': {'ed25519:a': {}}}]
            with patch.object(doctor, 'command', return_value=None), \
                    patch.object(doctor.socket, 'getaddrinfo', return_value=[object()]), \
                    patch.object(doctor, 'public_json', side_effect=replies):
                result = doctor.diagnose(root, 'chat.example', True)
            checks = {c['check']: c['status'] for c in result['checks']}
            self.assertEqual([checks['https_federation_' + n] for n in ('well_known', 'version', 'keys')], ['pass'] * 3)


if __name__ == '__main__':
    unittest.main()
