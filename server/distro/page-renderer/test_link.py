# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Link to the execution host: one fixed command, one frame each way, no repeated call."""
import io
import socket
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path

import wire

sys.path.insert(0, str(Path(__file__).parent / 'link'))
import link  # noqa: E402
import relay  # noqa: E402

CONFIG = {'target': 'guduu-link@10.174.0.9', 'known_hosts': '/etc/guduu-page-renderer-link/known_hosts', 'caller_uid': 65532}
STEP = {'schema': wire.SESSION_SCHEMA, 'op': 'close', 'session': 'a' * 32}


class Duplex(io.BytesIO):
    """Reads the request, collects the answer."""
    def __init__(self, request):
        super().__init__()
        self.source = io.BytesIO()
        wire.write(self.source, request)
        self.source.seek(0)

    def read(self, size=-1):
        return self.source.read(size)


class Link(unittest.TestCase):
    def pass_on(self, request, answer):
        def run(args, **options):
            self.calls.append((args, wire.read(io.BytesIO(options['input']))))
            if isinstance(answer, Exception):
                raise answer
            frame = io.BytesIO()
            wire.write(frame, answer)
            return subprocess.CompletedProcess(args, 0, frame.getvalue())
        self.calls, stream = [], Duplex(request)
        link.handle(stream, CONFIG, '/run/credentials/x/key', run)
        return wire.read(io.BytesIO(stream.getvalue()))

    def test_pinned_host_and_unchanged_frame(self):
        answer = {'schema': wire.SESSION_SCHEMA, 'state': 'closed'}
        self.assertEqual(self.pass_on(STEP, answer), answer)
        (args, sent), = self.calls
        self.assertEqual(sent, STEP)
        self.assertEqual(args[-1], 'guduu-link@10.174.0.9')
        for part in ('StrictHostKeyChecking=yes', 'BatchMode=yes', 'ClearAllForwardings=yes', 'IdentityFile=/run/credentials/x/key'):
            self.assertIn(part, args)

    def test_doubt_closes_without_answer_or_repeat(self):
        for answer in (subprocess.TimeoutExpired('ssh', 65), subprocess.CalledProcessError(255, 'ssh'), {'schema': 'other', 'state': 'closed'}):
            with self.assertRaises((subprocess.SubprocessError, ValueError)):
                self.pass_on(STEP, answer)
            self.assertEqual(len(self.calls), 1)
        with self.assertRaises(ValueError):
            self.pass_on({'schema': 'other'}, {})
        self.assertEqual(self.calls, [])

    def test_configuration_cannot_add_ssh_options(self):
        for bad in ({'target': '-oProxyCommand=x'}, {'target': 'root@host -v'}, {'known_hosts': 'x'}):
            with self.assertRaises(ValueError):
                link.command({**CONFIG, **bad}, 'k')

    def test_relay_reaches_only_the_renderer_socket(self):
        folder = self.enterContext(tempfile.TemporaryDirectory(dir='/tmp'))
        with socket.socket(socket.AF_UNIX) as server:
            server.bind(folder + '/s')
            server.listen(1)

            def answer():
                stream = server.accept()[0]
                with stream, stream.makefile('rwb') as pipe:
                    wire.write(pipe, {'echo': wire.read(pipe)})
            threading.Thread(target=answer, daemon=True).start()
            source, out = io.BytesIO(), io.BytesIO()
            wire.write(source, STEP)
            source.seek(0)
            relay.relay(source, out, folder + '/s')
        self.assertEqual(wire.read(io.BytesIO(out.getvalue())), {'echo': STEP})


if __name__ == '__main__':
    unittest.main()
