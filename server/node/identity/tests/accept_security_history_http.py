# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""P0-03 acceptance against a real loopback HTTP server, never live user data.

Run with tests/helpers.py on PYTHONPATH inside the deployed Identity image.
--serve exposes disposable browser fixtures only; publish its port on loopback.
"""
import argparse
import http.cookiejar
import json
import re
import threading
import time
from datetime import timedelta
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import HTTPCookieProcessor, Request, build_opener
from unittest.mock import patch

from sqlalchemy import insert, select, update
from werkzeug.serving import WSGIRequestHandler, make_server
from helpers import Harness
from guduu_node_identity.schema import account, event


class QuietHandler(WSGIRequestHandler):
    def log(self, *args, **kwargs):
        pass


class Browser:
    def __init__(self, base):
        self.base = base
        self.opener = build_opener(HTTPCookieProcessor(http.cookiejar.CookieJar()))

    def request(self, path, data=None):
        req = Request(self.base + path,
                      data=urlencode(data).encode() if data is not None else None,
                      headers={'Accept-Language': 'en'})
        try:
            result = self.opener.open(req, timeout=10)
        except HTTPError as error:
            result = error
        return result.status, result.read().decode(), dict(result.headers), result.url

    def csrf(self, path='/login'):
        return re.search(r'name="csrf" value="([^"]+)"', self.request(path)[1]).group(1)

    def login(self, harness, email):
        csrf = self.csrf()
        self.request('/login', {'email': email, 'csrf': csrf})
        code = harness.mailbox.last_code(email)
        status, body, _, _ = self.request('/login/verify', {'code': code, 'csrf': csrf})
        assert status == 200 and 'Account security history' in body


def seed(h, address, count=56):
    with h.engine.begin() as conn:
        for _ in range(count):
            conn.execute(insert(event).values(kind='login', subject=address, ok=True,
                created_at=int(h.clock()), detail='DO_NOT_EXPOSE', ip_hash='PRIVATE_IP'))


def run():
    h = Harness()
    h.app.config['SESSION_COOKIE_SECURE'] = False
    server = make_server('127.0.0.1', 0, h.app, request_handler=QuietHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = 'http://127.0.0.1:' + str(server.server_port)
    owner, other, anonymous = Browser(base), Browser(base), Browser(base)
    passed = []
    def check(name, condition):
        assert condition, name
        passed.append(name)
    try:
        check('anonymous-json-401', anonymous.request('/account/security.json')[0] == 401)
        owner.login(h, 'owner@example.com')
        with h.engine.connect() as conn:
            address = conn.execute(select(account.c.address)).scalar_one()
        seed(h, address)
        first = json.loads(owner.request('/account/security.json')[1])
        second = json.loads(owner.request('/account/security.json?before=' + first['next'])[1])
        check('pagination-50-plus-7', len(first['rows']) == 50 and len(second['rows']) == 7 and second['next'] is None)
        check('pagination-no-overlap', len({r['id'] for r in first['rows'] + second['rows']}) == 57)
        status, html, headers, _ = owner.request('/account/security')
        check('html-pagination-link', status == 200 and html.count('<small>') == 50 and
              '/account/security?before=' + first['next'] in html)
        check('html-last-page', owner.request('/account/security?before=' + first['next'])[1].count('<small>') == 7)
        check('no-diagnostics-cache', headers.get('Cache-Control') == 'no-store' and
              'DO_NOT_EXPOSE' not in html and 'PRIVATE_IP' not in html)
        other.login(h, 'other@example.com')
        other_rows = json.loads(other.request('/account/security.json')[1])['rows']
        check('two-session-isolation', len(other_rows) == 1 and other_rows[0]['id'] not in {r['id'] for r in first['rows'] + second['rows']})
        check('target-account-rejected', other.request('/account/security.json?address=' + address)[0] == 400)
        check('malformed-cursor-rejected', owner.request('/account/security.json?before=-1')[0] == 400)
        check('writes-rejected', owner.request('/account/security.json', {'subject': 'other'})[0] == 405)
        csrf = owner.csrf('/')
        owner.request('/logout', {'csrf': csrf})
        check('logout-session-rejected', owner.request('/account/security.json')[0] == 401)
        owner.login(h, 'owner@example.com')
        check('logout-record-visible-after-login', any(r['kind'] == 'logout' for r in json.loads(owner.request('/account/security.json')[1])['rows']))
        with h.engine.begin() as conn:
            conn.execute(update(account).where(account.c.address == address).values(status='disabled'))
        check('disabled-session-json-401', owner.request('/account/security.json')[0] == 401)
        check('disabled-session-html-login', '/login' in owner.request('/account/security')[3])
        check('other-account-still-works', other.request('/account/security.json')[0] == 200)
        h.app.permanent_session_lifetime = timedelta(seconds=1)
        time.sleep(2.1)
        check('expired-cookie-json-401', other.request('/account/security.json')[0] == 401)
        check('expired-cookie-html-login', '/login' in other.request('/account/security')[3])
        h.app.permanent_session_lifetime = timedelta(hours=12)
        other.login(h, 'other@example.com')
        event.drop(h.engine)
        status, body, _, _ = other.request('/account/security.json')
        check('database-failure-json-503', status == 503 and json.loads(body) == {'error': 'SECURITY_HISTORY_UNAVAILABLE'})
        status, body, _, _ = other.request('/account/security')
        check('database-failure-html-503', status == 503 and 'Unable to continue right now' in body and 'No security records yet' not in body and '<small>' not in body and 'SELECT' not in body)
        event.create(h.engine)
        check('database-restored-empty-page', 'No security records yet' in other.request('/account/security')[1])
        print(json.dumps({'passed': len(passed), 'checks': passed}, indent=2), flush=True)
    finally:
        server.shutdown()
        thread.join(timeout=5)
        h.engine.dispose()


def serve():
    h = Harness()
    h.app.config['SESSION_COOKIE_SECURE'] = False
    h.login('pagination@example.com')
    with h.engine.connect() as conn:
        address = conn.execute(select(account.c.address)).scalar_one()
    seed(h, address)
    # Synthetic email delivery only: a fixed fixture code, never live credentials.
    with patch('guduu_node_identity.service.generate_code', return_value='123456'):
        server = make_server('0.0.0.0', 18763, h.app, request_handler=QuietHandler)
        print('Disposable pagination fixture ready', flush=True)
        server.serve_forever()


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--serve', action='store_true')
    args = parser.parse_args()
    serve() if args.serve else run()
