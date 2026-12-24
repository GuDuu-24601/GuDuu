# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Open one public page in a fresh browser, let its scripts run, return the final HTML.

Read only: no clicks, typing, forms, sign-in, downloads, media, frames or sockets, and only
GET requests leave the page. Runs once per container. The container has no route except
the proxy, no mounts and no data, and is deleted afterwards.
"""
import os
import sys
import time
from urllib.parse import urljoin

from wire import HTML_LIMIT, SCHEMA, address, read, write

LOADS = ('script', 'stylesheet', 'xhr', 'fetch')
TOTAL, SETTLE, REQUESTS = 22, 6, 200


def launch(playwright, proxy, **extra):
    options = ['--disable-quic', '--disable-dev-shm-usage', '--force-webrtc-ip-handling-policy=disable_non_proxied_udp',
               '--disable-background-networking', '--disable-component-update', '--no-first-run']
    return playwright.chromium.launch(headless=True, proxy={'server': proxy, 'bypass': '<-loopback>'},
                                      args=options + extra.pop('args', []), **extra)


def new_page(browser, width, height):
    context = browser.new_context(accept_downloads=False, service_workers='block', viewport={'width': width, 'height': height},
                                  permissions=[], ignore_https_errors=False)
    page = context.new_page()
    context.route_web_socket('**/*', lambda socket: socket.close())
    context.on('page', lambda other: other.close() if other != page else None)
    return context, page


def same_host(url, host):
    try:
        return address(url.split('#', 1)[0]).netloc == host
    except ValueError:
        return None


def guard_redirects(context, page, refuse, kinds=('Document',)):
    """The browser follows server redirects without asking route(), so stop them at the answer."""
    guard = context.new_cdp_session(page)

    def answered(event):
        target = next((h['value'] for h in event.get('responseHeaders', []) if h['name'].lower() == 'location'), None)
        if event.get('responseStatusCode') in (301, 302, 303, 307, 308) and target and refuse(event, urljoin(event['request']['url'], target)):
            guard.send('Fetch.failRequest', {'requestId': event['requestId'], 'errorReason': 'BlockedByClient'})
        else:
            guard.send('Fetch.continueRequest', {'requestId': event['requestId']})
    guard.on('Fetch.requestPaused', answered)
    guard.send('Fetch.enable', {'patterns': [{'urlPattern': '*', 'resourceType': kind, 'requestStage': 'Response'} for kind in kinds]})


def render(playwright, url, proxy, **extra):
    host = address(url).netloc
    started, seen = time.monotonic(), {'count': 0, 'moved': False}
    browser = launch(playwright, proxy, **extra)
    try:
        context, page = new_page(browser, 1280, 1600)

        def route(item):
            request = item.request
            seen['count'] += 1
            try:
                main = request.is_navigation_request() and request.frame == page.main_frame
            except Exception:
                return item.abort()  # A popup's first request, before its frame exists.
            same = same_host(request.url, host)
            if same is None:
                return item.abort()
            if main and not same:
                seen['moved'] = True
            if (request.method != 'GET' or seen['count'] > REQUESTS or (not same if main else request.resource_type not in LOADS)):
                return item.abort()
            item.continue_()
        context.route('**/*', route)

        def refuse(event, target):
            if same_host(target, host):
                return False
            seen['moved'] = True
            return True
        guard_redirects(context, page, refuse)
        page.on('dialog', lambda dialog: dialog.dismiss())
        answers = []
        page.on('response', lambda r: answers.append(r) if r.request.is_navigation_request() and r.frame == page.main_frame else None)
        try:
            response = page.goto(url, wait_until='domcontentloaded', timeout=15000)
        except Exception:
            return {'state': 'redirect_blocked' if seen['moved'] else 'page_unavailable'}
        if response is None:
            return {'state': 'page_unavailable'}
        remaining = min(SETTLE, TOTAL - (time.monotonic() - started))
        try:
            page.wait_for_load_state('networkidle', timeout=max(500, remaining * 1000))
        except Exception:
            pass  # Pages that keep polling are read as they are.
        # Second check of every hop and of where the page ended.
        for address_seen in [r.url for r in answers] + [page.url]:
            if not same_host(address_seen, host):
                return {'state': 'redirect_blocked'}
        status = answers[-1].status if answers else response.status
        if status != 200:
            return {'state': 'page_unavailable', 'http_status': status}
        if (answers[-1] if answers else response).headers.get('content-type', '').split(';')[0].strip().lower() != 'text/html':
            return {'state': 'unsupported_format'}
        # Elements hidden by style are marked, so the reader drops them like the hidden attribute.
        size = page.evaluate("""() => { for (const e of document.body ? document.body.querySelectorAll('*') : [])
            if (getComputedStyle(e).display === 'none') e.setAttribute('hidden', ''); return document.documentElement.outerHTML.length }""")
        if size > HTML_LIMIT:
            return {'state': 'page_too_large'}
        html = page.content()
        if len(html.encode('utf-8', 'replace')) > HTML_LIMIT:
            return {'state': 'page_too_large'}
        return {'state': 'rendered', 'html': html}
    finally:
        browser.close()


def main():
    from playwright.sync_api import sync_playwright
    request = read(sys.stdin.buffer)
    with sync_playwright() as playwright:
        # gVisor and the one-use container are the sandbox; Chromium's own needs host privileges.
        result = render(playwright, request['url'], os.environ['RENDER_PROXY'], chromium_sandbox=False)
    write(sys.stdout.buffer, {'schema': SCHEMA, 'url': request['url'], **result})


if __name__ == '__main__':
    main()
