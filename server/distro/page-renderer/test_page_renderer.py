# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Renderer checks. Browser tests use a local HTTPS site through the real proxy and need Chrome."""
import contextlib
import http.server
import io
import os
import shutil
import socket
import ssl
import subprocess
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

import proxy
import serve
import wire

CONFIG = {'image': 'sha256:' + 'a' * 64, 'runtime': 'runsc', 'network': 'guduu-render', 'proxy': 'http://172.30.9.2:8767', 'caller_uid': 65532}
URL = 'https://shop.test/'


def addresses(*values):
    return [(socket.AF_INET6 if ':' in v else socket.AF_INET, socket.SOCK_STREAM, 6, '', (v, 443)) for v in values]


class Contract(unittest.TestCase):
    def test_container_is_isolated_and_pinned(self):
        command = serve.command(CONFIG, 'x')
        for part in ('--rm', '--read-only', '--cap-drop=ALL', '--security-opt=no-new-privileges', '--runtime=runsc', '--pull=never'):
            self.assertIn(part, command)
        self.assertFalse([v for v in command if v in ('-v', '--volume', '--mount', '--privileged', '-p')])
        for change in ({'image': 'page:latest'}, {'runtime': 'runc'}, {'network': 'host'}, {'network': 'bridge'}, {'proxy': 'http://proxy:80'}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                serve.command({**CONFIG, **change}, 'x')

    def exchange(self, request, run):
        stream = io.BytesIO()
        wire.write(stream, request)
        stream.seek(0)

        class Duplex(io.BytesIO):
            def read(self, n=-1):
                return stream.read(n)
        out = Duplex()
        serve.handle(out, CONFIG, run)
        return wire.read(io.BytesIO(out.getvalue()))

    def test_one_request_one_container_and_kill_on_doubt(self):
        calls = []

        def run(args, **options):
            calls.append(args[1])
            frame = io.BytesIO()
            wire.write(frame, {**wire.read(io.BytesIO(options['input'])), **reply})
            return subprocess.CompletedProcess(args, 0, frame.getvalue())
        reply = {'state': 'rendered', 'html': '<p>價格 45</p>'}
        request = {'schema': wire.SCHEMA, 'url': URL}
        self.assertEqual(self.exchange(request, run)['html'], '<p>價格 45</p>')
        self.assertEqual(calls, ['run'])

        def slow(args, **options):
            calls.append(args[1])
            if args[1] == 'run':
                raise subprocess.TimeoutExpired(args, 1)
        calls.clear()
        self.assertEqual(self.exchange(request, slow)['state'], 'page_unavailable')
        self.assertEqual(calls, ['run', 'kill'])
        for bad in ({'schema': wire.SCHEMA, 'url': 'http://shop.test/'}, {**request, 'cookie': 'a'}, {'url': URL}):
            calls.clear()
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                self.exchange(bad, slow)
            self.assertEqual(calls, [])

    def test_proxy_reaches_checked_public_addresses_only(self):
        with patch.object(proxy.socket, 'getaddrinfo', return_value=addresses('93.184.216.34')) as lookup:
            self.assertEqual(proxy.resolve('Example.com')[1], ('93.184.216.34', 443))
            self.assertEqual(lookup.call_args.args[0], 'example.com.')
            for name in ('localhost', 'metadata', 'db.internal', 'printer.local'):
                with self.subTest(name=name), self.assertRaises(ValueError):
                    proxy.resolve(name)
            with self.assertRaises(ValueError):
                proxy.resolve('example.com', [proxy.ipaddress.ip_network('93.184.216.0/24')])
        for value in (['10.0.0.1'], ['93.184.216.34', '127.0.0.1'], ['169.254.169.254'], ['100.64.0.1'], ['::1'],
                      ['::ffff:10.0.0.1'], ['64:ff9b::a00:1'], ['2002:a00:1::'], ['224.0.0.1'], []):
            with self.subTest(value=value), patch.object(proxy.socket, 'getaddrinfo', return_value=addresses(*value)), self.assertRaises(ValueError):
                proxy.resolve('rebind.example.com')


PAGES = {
    '/': ('text/html', '''<html><head><title>x</title><style>.menu{display:none}</style></head><body><div id=a></div><p class=menu>Hidden menu</p>
<script src=/app.js></script></body></html>'''),
    '/app.js': ('text/javascript', '''fetch('/price').then(r=>r.json()).then(v=>{document.getElementById('a').innerHTML='<p>Price '+v.price+'</p>'});
fetch('/write',{method:'POST',body:'x'}).catch(()=>{});navigator.sendBeacon('/write','x');new Image().src='/pixel';
fetch('https://other.test/api').catch(()=>{});try{new WebSocket('wss://shop.test/socket')}catch(e){};window.open('/popup');alert(1)'''),
    '/price': ('application/json', '{"price": 45}'),
    '/leave': ('text/html', "<p>Leaving</p><script>location.href='https://other.test/'</script>"),
    '/plain': ('text/plain', 'plain'),
    '/endless': ('text/html', "<p>Ready</p><script>setInterval(()=>fetch('/price'),50)</script>"),
    '/form': ('text/html', "<form id=f method=post action=/write><input name=a></form><p>Form</p><script>f.submit()</script>"),
}


class Site(http.server.BaseHTTPRequestHandler):
    hits = []

    def log_message(self, *args):
        pass

    def answer(self):
        Site.hits.append((self.command, self.headers.get('Host'), self.path))
        if self.path in ('/moved', '/away'):
            self.send_response(302)
            self.send_header('Location', '/' if self.path == '/moved' else 'https://other.test/')
            self.send_header('Content-Length', '0')
            self.end_headers()
            return
        kind, text = PAGES.get(self.path, ('text/html', 'missing'))
        raw = text.encode()
        self.send_response(200 if self.path in PAGES else 404)
        self.send_header('Content-Type', kind)
        self.send_header('Content-Length', str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)
    do_GET = do_POST = do_HEAD = answer


def browser_options():
    try:
        import playwright.sync_api  # noqa: F401
    except ImportError:
        return None
    if os.environ.get('RENDER_TEST_CHANNEL'):
        return {'channel': os.environ['RENDER_TEST_CHANNEL']}
    return {} if os.environ.get('RENDER_TEST_BUNDLED') else None


@unittest.skipUnless(browser_options() is not None, 'Set RENDER_TEST_CHANNEL=chrome or RENDER_TEST_BUNDLED=1')
class Browser(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.folder = tempfile.mkdtemp()
        cls.addClassCleanup(shutil.rmtree, cls.folder)
        key, cert = (str(Path(cls.folder, n)) for n in ('key', 'cert'))
        subprocess.run(['openssl', 'req', '-x509', '-newkey', 'rsa:2048', '-nodes', '-days', '2', '-keyout', key, '-out', cert, '-subj', '/CN=shop.test',
                        '-addext', 'subjectAltName=DNS:shop.test,DNS:other.test'], check=True, capture_output=True)
        pin = subprocess.run("openssl x509 -in '%s' -pubkey -noout | openssl pkey -pubin -outform der | openssl dgst -sha256 -binary | openssl base64" % cert,
                             shell=True, check=True, capture_output=True, text=True).stdout.strip()
        site = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Site)
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(cert, key)
        site.socket = context.wrap_socket(site.socket, server_side=True)
        tunnel = proxy.Server(('127.0.0.1', 0))
        for server in (site, tunnel):
            threading.Thread(target=server.serve_forever, daemon=True).start()
            cls.addClassCleanup(server.server_close)
            cls.addClassCleanup(server.shutdown)
        cls.asked = []

        def local(host, deny=()):
            cls.asked.append(host)
            return socket.AF_INET, site.server_address
        cls.enterClassContext(patch.object(proxy, 'resolve', local))
        cls.options = {**browser_options(), 'args': ['--ignore-certificate-errors-spki-list=' + pin]}
        cls.tunnel = 'http://127.0.0.1:%d' % tunnel.server_address[1]

    def open(self, path):
        import render
        from playwright.sync_api import sync_playwright
        Site.hits.clear()
        with sync_playwright() as playwright:
            return render.render(playwright, 'https://shop.test' + path, self.tunnel, **{k: list(v) if k == 'args' else v for k, v in self.options.items()})

    def test_scripts_run_but_nothing_is_written_or_followed(self):
        result = self.open('/')
        self.assertEqual(result['state'], 'rendered')
        self.assertIn('<p>Price 45</p>', result['html'])
        self.assertRegex(result['html'], r'<p class="menu" hidden="">')
        self.assertEqual({h[0] for h in Site.hits}, {'GET'})
        self.assertFalse([h for h in Site.hits if h[2] in ('/write', '/pixel', '/popup', '/socket')])
        # Branded Chrome also contacts Google by itself; the image uses plain Chromium.
        extra = {h for h in self.asked if not (self.options.get('channel') == 'chrome' and h.endswith(('.google.com', '.googleapis.com', '.gstatic.com')))}
        self.assertTrue(extra <= {'shop.test', 'other.test'}, extra)

    def test_redirects_stay_on_the_approved_host(self):
        self.assertIn('Price 45', self.open('/moved')['html'])
        self.assertEqual(self.open('/away')['state'], 'redirect_blocked')
        self.assertFalse([h for h in Site.hits if h[1] == 'other.test'])
        left = self.open('/leave')
        self.assertNotIn('Price 45', left.get('html', ''))
        self.assertNotIn(('GET', 'other.test', '/'), Site.hits)

    def test_other_answers(self):
        self.assertEqual(self.open('/none'), {'state': 'page_unavailable', 'http_status': 404})
        self.assertEqual(self.open('/plain')['state'], 'unsupported_format')
        self.assertIn('Ready', self.open('/endless')['html'])
        self.open('/form')
        self.assertFalse([h for h in Site.hits if h[0] != 'GET'])


if __name__ == '__main__':
    unittest.main()
