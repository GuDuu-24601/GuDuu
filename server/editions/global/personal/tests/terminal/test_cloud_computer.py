# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Cloud computer tools: one card names the copied files; commands never run twice."""
import base64
import contextlib
import hashlib
import json
import os
import sqlite3
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from guduu_personal.catalog import launch_policy
from guduu_personal.privacy.privacy_tasks import PrivacyPause
from guduu_personal.search import public_page_reader as pages
from guduu_personal.terminal import cloud_coding, cloud_computer as computer

CSV = b'day,total\n1,20\n2,22\n'


def encoded(raw, name, **extra):
    return {'name': name, 'size': len(raw), 'digest': hashlib.sha256(raw).hexdigest(), **extra}


class Worker:
    """The parts of distro/cloud-coding/worker.py these tools rely on."""
    def __init__(self):
        self.computer, self.files, self.commands, self.calls, self.fail = None, {}, {}, [], None

    def __call__(self, action, owner, **q):
        self.calls.append((action, q))
        if self.fail and action == self.fail[0]:
            raise computer.Unavailable(self.fail[1])
        if action == 'personal':
            self.computer = self.computer or q['id']
        if action in ('personal', 'personal_status'):
            return {'state': 'active' if self.computer else 'none', 'id': self.computer, 'remaining_seconds': 1800, 'commands': list(self.commands.values())}
        if action == 'put':
            self.files['files/' + q['name']] = base64.b64decode(q['content'])
            return {'path': 'files/' + q['name']}
        if action == 'get':
            if q['path'] not in self.files:
                raise computer.Unavailable('FILE_UNAVAILABLE')
            raw = self.files[q['path']]
            return {'content': base64.b64encode(raw).decode(), 'sha256': hashlib.sha256(raw).hexdigest()}
        if action == 'list':
            return {'files': [{'path': p, 'size': len(v)} for p, v in self.files.items()], 'more': False}
        if action == 'command':
            if q['request'] not in self.commands:
                self.commands[q['request']] = {'id': q['request'], 'state': 'succeeded', 'exit_code': 0, 'output': f'run {len(self.commands) + 1}'}
            return {k: v for k, v in self.commands[q['request']].items() if k != 'output'}
        if action == 'erase':
            self.computer = None
            return {'state': 'erased'}


class Computer(unittest.TestCase):
    def setUp(self):
        self.database = sqlite3.connect(':memory:')
        self.database.row_factory = sqlite3.Row
        self.database.executescript('CREATE TABLE turns(id,actor,thread,status,created,document);CREATE TABLE attachments(id,actor,thread,turn_id,document);CREATE TABLE deleted_conversations(actor,id)')
        original = base64.b64encode(CSV).decode()
        upload = encoded(CSV, 'sales.csv', id='u1')
        made = encoded(b'note', 'note.md', format='md', content='note')
        for turn, thread, status, doc in (('t1', 'here', 'succeeded', {'attachments': [upload], 'generated_file': made}), ('t2', 'elsewhere', 'succeeded', {'generated_file': encoded(b'secret', 'other.md', format='md', content='secret')})):
            self.database.execute('INSERT INTO turns VALUES(?,?,?,?,?,?)', (turn, 'owner', thread, status, 1, json.dumps(doc)))
        self.database.execute('INSERT INTO attachments VALUES(?,?,?,?,?)', ('u1', 'owner', 'here', 't1', json.dumps({**upload, 'original': original})))
        self.app = SimpleNamespace(database=lambda: contextlib.nullcontext(self.database), unseal=lambda actor, key, value: json.loads(value))
        self.results, self.worker = {}, Worker()
        self.enterContext(patch.object(computer, 'rpc', self.worker))
        self.admit = self.enterContext(patch.object(pages, 'admit'))
        self.plan = self.enterContext(patch.object(cloud_coding, 'entitlement', return_value=2000000000))
        self.id = hashlib.sha256(CSV).hexdigest()[:12]
        self.session = self.again()

    def again(self):
        reads = SimpleNamespace(app=self.app, actor='owner', identity='task', thread='here', doc={}, results=json.loads(json.dumps(self.results)), check=Mock())

        def save(key, value):
            reads.results[key] = self.results[key] = json.loads(json.dumps(value))
        reads.save = save
        return computer.Session(reads)

    def test_look_is_free_and_lists_only_this_conversation(self):
        seen = self.session.look({})
        self.assertEqual((seen['status'], seen['approved_in_this_reply']), ('none', False))
        self.assertEqual({f['name'] for f in seen['conversation_files']}, {'sales.csv', 'note.md'})
        self.assertEqual([a for a, _ in self.worker.calls], ['personal_status'])
        self.admit.assert_not_called()

    def test_card_names_the_files_then_everything_resumes_once(self):
        self.admit.side_effect = PrivacyPause({'id': 'card'})
        with self.assertRaises(PrivacyPause):
            self.session.start({'files': self.id})
        self.assertEqual(self.admit.call_args.args[2:], (computer.TARGET, {'operation': 'use_cloud_computer', 'computer': computer.USE,
                         'files': [{'name': 'sales.csv', 'size': len(CSV), 'sha256': hashlib.sha256(CSV).hexdigest()}]}))
        self.assertEqual(self.worker.calls, [])
        self.admit.side_effect = None

        def work(session):
            started = session.start({'files': self.id})
            first = session.run({'command': 'python3 sum.py'})
            second = session.run({'command': 'python3 sum.py'})
            return started, first, second, session.deliver({'path': 'files/sales.csv'})
        session = self.again()
        done = work(session)
        self.assertEqual((done[0]['copied'], done[1]['output'], done[2]['output'], done[3]['status']), (['files/sales.csv'], 'run 1', 'run 2', 'attached'))
        self.assertEqual(session.reads.doc['generated_file']['digest'], hashlib.sha256(CSV).hexdigest())
        approvals = self.admit.call_count

        session, before = self.again(), len(self.worker.calls)
        self.assertEqual(work(session), done)
        self.assertEqual([a for a, _ in self.worker.calls[before:]], ['get'])
        self.assertEqual((self.admit.call_count, len(self.worker.commands)), (approvals, 2))
        self.assertIn('generated_file', session.reads.doc)

    def test_interrupted_command_is_asked_for_by_the_same_number(self):
        self.session.start({})
        self.session.run({'command': 'make'})
        self.results['computer:2'] = {'mark': self.results['computer:2']['mark'], 'stage': 'started'}
        session = self.again()
        session.start({})
        self.assertEqual(session.run({'command': 'make'})['output'], 'run 1')
        self.assertEqual(len(self.worker.commands), 1)

    def test_plan_start_and_worker_limits(self):
        with self.assertRaisesRegex(ValueError, 'start_the_cloud_computer_first'):
            self.session.run({'command': 'ls'})
        with self.assertRaisesRegex(ValueError, 'use_up_to_five_ids'):
            self.session.start({'files': hashlib.sha256(b'secret').hexdigest()[:12]})
        self.plan.return_value = 0
        self.assertEqual(self.session.start({})['reason'], 'MAX_MEMBERSHIP_REQUIRED')
        self.admit.assert_not_called()
        self.plan.return_value = 2000000000
        self.worker.fail = ('personal', 'DAILY_TIME_LIMIT')
        self.assertIn('midnight UTC', self.session.start({})['next'])
        self.worker.fail = None
        self.session.start({})
        self.worker.fail = ('command', 'EXECUTION_CONNECTION_UNCERTAIN')
        self.assertIn('unknown', self.session.run({'command': 'ls'})['next'])

    def test_only_one_supported_and_unchanged_file_is_attached(self):
        self.session.start({})
        self.worker.files.update({'run.sh': b'x', 'big.csv': b'x' * (computer.LIMIT + 1), 'a.csv': b'1', 'b.csv': b'2'})
        with self.assertRaisesRegex(ValueError, 'unsupported_result_format'):
            self.session.deliver({'path': 'run.sh'})
        self.assertEqual(self.session.deliver({'path': 'big.csv'})['reason'], 'FILE_LIMIT')
        self.assertEqual(self.session.deliver({'path': 'a.csv'})['status'], 'attached')
        with self.assertRaisesRegex(ValueError, 'one_file_per_reply'):
            self.session.deliver({'path': 'b.csv'})

    def test_erase_needs_its_own_card(self):
        self.assertEqual(self.session.erase({})['status'], 'nothing_to_erase')
        self.worker.computer = 'c' * 32
        self.admit.side_effect = PrivacyPause({})
        with self.assertRaises(PrivacyPause):
            self.session.erase({})
        self.assertNotIn('erase', [a for a, _ in self.worker.calls])
        self.admit.side_effect = None
        session = self.again()
        session.erase({})
        self.assertEqual(session.erase({}), {'status': 'erased'})
        self.assertEqual(self.admit.call_args.args[3], {'operation': 'erase_cloud_computer', 'computer': computer.ERASE})

    def test_release_option_and_connection(self):
        names = ('cloud_computer_look', 'cloud_computer_start', 'cloud_computer_run', 'cloud_computer_deliver', 'cloud_computer_erase')
        for options, expected in ((None, False), (('cloud-computer', 'cloud-browser', 'cloud-browser-actions', 'gmail-read', 'page-watch'), True)):
            with launch_policy.using('personal-v1', options):
                self.assertEqual(launch_policy.allowed('services', 'computer.use'), expected)
                self.assertEqual({launch_policy.allowed('dialogue_tools', n) for n in names}, {expected})
                self.assertFalse(launch_policy.allowed('capabilities', 'cloud.command'))
        self.assertEqual({t.name for t in self.session.tools(computer_tool, lambda f: f)}, set(names))
        for value, expected in (('', False), ('relative.sock', False), ('/run/x.sock', True)):
            with patch.dict(os.environ, {'PERSONAL_COMPUTER_SOCKET': value}):
                self.assertEqual(computer.configured(), expected)


def computer_tool(name, *rest):
    from guduu_personal.execution.tool_protocol import Tool, registry
    tool = Tool(name, *rest)
    registry([tool])
    return tool


if __name__ == '__main__':
    unittest.main()
