# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Cloud browser reading: own card, own release option, only after an empty plain read."""
import json
import os
import shutil
import socket
import struct
import tempfile
import threading
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock, patch

from guduu_personal.billing import task_budget
from guduu_personal.catalog import launch_policy
from guduu_personal.privacy import privacy_boundary as boundary, privacy_tasks
from guduu_personal.search import authorized_read_tools, page_render_client as client, public_page_reader as pages

URL = 'https://shop.example.com/kettle'


def page(*lines, **extra):
    return {'status': 'read', 'paragraph_count': len(lines), 'paragraphs': [{'id': f'P{i}', 'text': t} for i, t in enumerate(lines, 1)], **extra}


class Client(unittest.TestCase):
    def serve(self, reply, mode=0o600):
        folder = tempfile.mkdtemp(dir='/tmp')
        self.addCleanup(shutil.rmtree, folder)
        path = folder + '/r.sock'
        listener = socket.socket(socket.AF_UNIX)
        listener.bind(path)
        os.chmod(path, mode)
        self.addCleanup(listener.close)
        self.seen = []
        near, far = socket.socketpair()  # CI blocks every connect, local ones included.
        self.addCleanup(near.close)

        def answer():
            with far:
                size = struct.unpack('!I', client._exact(far, 4))[0]
                self.seen.append(json.loads(client._exact(far, size)))
                raw = reply if type(reply) is bytes else json.dumps(reply).encode()
                try:
                    far.sendall(struct.pack('!I', len(raw)) + raw)
                except OSError:
                    pass
        threading.Thread(target=answer, daemon=True).start()
        env = patch.dict(os.environ, {'PERSONAL_PAGE_RENDERER_SOCKET': path})
        env.start()
        self.addCleanup(env.stop)
        self.opened = []
        stream = MagicMock(wraps=near)
        stream.connect = self.opened.append
        stream.__enter__, stream.__exit__ = (lambda *a: stream), (lambda *a: near.close())
        factory = Mock(return_value=stream)
        self.addCleanup(lambda: [self.assertEqual(c.args, (socket.AF_UNIX, socket.SOCK_STREAM)) for c in factory.call_args_list])
        made = patch.object(client, 'socket', SimpleNamespace(AF_UNIX=socket.AF_UNIX, SOCK_STREAM=socket.SOCK_STREAM, socket=factory))
        made.start()
        self.addCleanup(made.stop)

    def test_sends_only_the_address(self):
        self.serve({'schema': client.SCHEMA, 'url': URL, 'state': 'rendered', 'html': '<p>45</p>'})
        self.assertEqual(client.render(URL)['html'], '<p>45</p>')
        self.assertEqual(self.seen, [{'schema': client.SCHEMA, 'url': URL}])
        self.assertEqual(self.opened, [client.endpoint()])

    def test_any_doubt_is_unavailable(self):
        good = {'schema': client.SCHEMA, 'url': URL, 'state': 'rendered', 'html': 'x'}
        for reply in (b'nonsense', [], {**good, 'url': URL + '2'}, {**good, 'html': None}, {**good, 'state': 'other'},
                      {**good, 'state': 'page_unavailable'}, {**good, 'html': 'x' * (client.HTML_LIMIT + 1)}):
            with self.subTest(reply=str(reply)[:60]):
                self.serve(reply)
                with self.assertRaisesRegex(RuntimeError, 'PAGE_RENDERER_UNAVAILABLE'):
                    client.render(URL)
        self.serve(good, mode=0o666)
        with self.assertRaises(RuntimeError):
            client.render(URL)
        with patch.dict(os.environ, {'PERSONAL_PAGE_RENDERER_SOCKET': ''}), self.assertRaises(RuntimeError):
            client.render(URL)


class Reading(unittest.TestCase):
    def test_own_card_before_the_browser_starts(self):
        host = SimpleNamespace(ROOT='/fixture')
        self.addCleanup(task_budget.end, task_budget.begin(host, 'owner', 'task'))
        boundary.bind_actor('owner', host.ROOT)
        self.addCleanup(boundary.clear_scope)
        html = '<head><title>t</title></head><body><p hidden="">menu</p><p>Price 45</p></body>'
        with (patch.object(boundary, 'required', return_value=True), patch('guduu_personal.privacy.privacy_pairing.required', return_value=True),
              patch.object(client, 'render', return_value={'state': 'rendered', 'html': html}) as render, patch.object(task_budget, 'ensure_dispatch'),
              patch.object(privacy_tasks, 'preflight_body', side_effect=privacy_tasks.PrivacyPause({})) as prepare):
            with self.assertRaises(privacy_tasks.PrivacyPause):
                pages.read('owner', 'task', URL, rendered=True)
            payload = prepare.call_args.args[0]['payload']
            self.assertEqual(payload, {'operation': 'render_public_page', 'method': 'GET', 'url': URL, 'browser': pages.BROWSER})
            card = {'id': 'a', 'digest': 'd', 'payload': payload}
            prepare.side_effect, prepare.return_value = None, card
            with patch.object(boundary, 'gateway', return_value={**card, 'digest': 'x'}), self.assertRaisesRegex(RuntimeError, 'RECEIPT_INVALID'):
                pages.read('owner', 'task', URL, rendered=True)
            render.assert_not_called()
            with patch.object(boundary, 'gateway', return_value=card):
                value = pages.read('owner', 'task', URL, rendered=True)
                self.assertEqual((value['paragraphs'], value['rendered']), ([{'id': 'P1', 'text': 'Price 45'}], True))
                self.assertIn('citation_key', value)
                for result, status in (({'state': 'redirect_blocked'}, 'redirect_blocked'), ({'state': 'page_unavailable', 'http_status': 403}, 'access_denied'),
                                       ({'state': 'rendered', 'html': '<input type=password>'}, 'login_required')):
                    render.return_value = result
                    self.assertEqual(pages.read('owner', 'task', URL, rendered=True)['status'], status)
                render.side_effect = RuntimeError('PAGE_RENDERER_UNAVAILABLE')
                self.assertEqual(pages.read('owner', 'task', URL, rendered=True)['status'], 'renderer_unavailable')

    def reader(self, *urls):
        reader = authorized_read_tools.Reads.__new__(authorized_read_tools.Reads)
        reader.actor, reader.identity, reader.results = 'owner', 'task', {}
        reader.doc = {'text': ' '.join(urls or (URL,))}
        reader.check = Mock()
        reader.save = lambda key, value: reader.results.__setitem__(key, value)
        return reader

    def test_only_after_an_empty_plain_read_and_once(self):
        reader = self.reader()
        with patch.object(pages, 'read') as read:
            with self.assertRaisesRegex(ValueError, 'read_the_page_first'):
                reader.rendered_page({'url': URL})
            read.assert_not_called()
            read.return_value = {'status': 'no_readable_text'}
            reader.public_page({'url': URL})
            read.return_value = page('Price 45', rendered=True)
            self.assertEqual(reader.rendered_page({'url': URL})['paragraphs'][0]['text'], 'Price 45')
            self.assertEqual(read.call_args.kwargs, {'rendered': True})
            reader.rendered_page({'url': URL})
            self.assertEqual(reader.public_page({'url': URL})['rendered'], True)
            self.assertEqual(read.call_count, 2)

    def test_readable_pages_and_a_third_page_are_refused(self):
        urls = [URL + str(n) for n in range(4)]
        reader = self.reader(*urls)
        with patch.object(pages, 'read') as read:
            read.return_value = page(*['A long paragraph of ordinary text. ' * 10] * 3)
            reader.public_page({'url': urls[0]})
            with self.assertRaisesRegex(ValueError, 'render_not_applicable'):
                reader.rendered_page({'url': urls[0]})
            read.return_value = page('Loading')
            for url in urls[1:]:
                reader.public_page({'url': url})
            read.return_value = {'status': 'redirect_blocked'}
            failed = reader.rendered_page({'url': urls[1]})
            self.assertEqual((failed['paragraphs'][0]['text'], failed['render_status']), ('Loading', 'redirect_blocked'))
            reader.rendered_page({'url': urls[2]})
            with self.assertRaisesRegex(ValueError, 'page_render_limit_reached'):
                reader.rendered_page({'url': urls[3]})

    def test_release_option(self):
        for options, expected in ((None, False), (('cloud-browser',), True), (('cloud-browser', 'gmail-read', 'page-watch'), True)):
            with launch_policy.using('personal-v1', options):
                self.assertEqual(launch_policy.allowed('services', 'page.render'), expected)
                self.assertEqual(launch_policy.allowed('dialogue_tools', 'public_page_render'), expected)


if __name__ == '__main__':
    unittest.main()
