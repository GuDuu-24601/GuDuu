# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""One temporary browser the assistant can operate on one public site, without sign-in.

Nothing the assistant typed leaves this container unseen. From the first typed or chosen
value every request of the page is stopped. `submit` presses one control and holds the one
request it causes; `send` lets exactly that request go after the owner approved it.
Passwords, codes, cards and payment controls are always left to the owner, who can take
over the page: the live picture leaves through its own socket, and while the owner has
control the assistant has none.
"""
import base64
import email.parser
import email.policy
import hashlib
import json
import os
import re
import select
import socket
import threading
import time
from urllib.parse import parse_qsl, urlsplit

from render import guard_redirects, launch, new_page, same_host
from wire import SESSION_SCHEMA, address, read, write

PATH, VIEW_PATH = '/tmp/session.sock', '/tmp/view.sock'
WIDTH, HEIGHT = 900, 1100
IDLE, LIFE = 11 * 60, 20 * 60
TYPED, REQUESTS, TEXT, BODY, ELEMENTS = 2000, 1500, 12000, 20000, 60
LOADS = ('script', 'stylesheet', 'xhr', 'fetch', 'image', 'font')
OWNER_FIELD = re.compile(r'passw|passcode|card.?(?:num|no)|credit.?card|\bcvv|\bcvc|security.?code|\biban\b|account.?number|routing|one.?time|\botp\b|verification.?code|'
                         r'\bssn\b|social.?security|passport|captcha|密\u7801|密碼|口令|卡\u53f7|卡號|\u9a8c\u8bc1\u7801|驗證碼|身份\u8bc1|身份證|\u62a4照|護照', re.I)
OWNER_PRESS = re.compile(r'\b(?:pay|buy|purchase|donate|checkout|check out|sign in|log ?in)\b|place (?:your )?order|order now|'
                         r'付款|支付|\u8d2d\u4e70|購買|下\u5355|下單|提交\u8ba2\u5355|提交訂單|\u7ed3\u8d26|結帳|充值|捐款|登[\u5f55錄]|登入', re.I)
# After the owner may have signed in, a plain click could change the account.
ACCOUNT_PRESS = re.compile(r'\b(?:delete|remove|cancel|unsubscribe|deactivate|close account|log ?out|sign ?out|confirm|approve|accept|transfer|withdraw|send|submit|save)\b|'
                           r'\u5220除|刪除|移除|取消|退\u8ba2|退訂|注\u9500|註銷|退出|登出|\u786e\u8ba4|確認|同意|\u8f6c\u8d26|轉帳|提\u73b0|提現|\u53d1送|發送|提交|保存|儲存', re.I)
KEYS = ('Enter', 'Backspace', 'Tab')
LOOK = r"""() => {
  const shown = e => { const r = e.getBoundingClientRect(), s = getComputedStyle(e); return r.width > 0 && r.height > 0 && s.visibility !== 'hidden' && s.display !== 'none' };
  window.__guduu = window.__guduu || { next: 1 };
  const clean = (v, n) => (v || '').replace(/\s+/g, ' ').trim().slice(0, n);
  const out = [];
  for (const e of document.querySelectorAll('a[href],button,input:not([type=hidden]),select,textarea,summary,[role=button],[role=link],[role=checkbox],[role=radio],[role=tab],[role=menuitem],[contenteditable=true]')) {
    if (!shown(e)) continue;
    if (!e.dataset.guduuRef) e.dataset.guduuRef = 'e' + window.__guduu.next++;
    const tag = e.tagName.toLowerCase(), type = (e.type || '').toLowerCase();
    const named = (e.getAttribute('aria-labelledby') || '').split(/\s+/).map(i => document.getElementById(i)?.innerText || '').join(' ');
    const label = clean([...(e.labels || [])].map(l => { const c = l.cloneNode(true); c.querySelectorAll('select,textarea,option').forEach(x => x.remove()); return c.textContent }).join(' '), 120);
    const item = { ref: e.dataset.guduuRef, kind: tag === 'a' ? 'link' : tag === 'input' ? type || 'text' : e.getAttribute('role') || tag,
      name: clean(e.getAttribute('aria-label') || named || label || (tag === 'input' && ['submit', 'button', 'reset'].includes(type) ? e.value : '') || e.innerText || e.placeholder || e.title || e.name, 120) };
    item.hint = [e.name, e.id, e.autocomplete, e.placeholder, label, item.name].join(' ').slice(0, 400);
    if (['text', 'search', 'email', 'tel', 'url', 'number', 'date', 'textarea'].includes(item.kind)) item.value = clean(e.value, 120);
    if (tag === 'select') { item.value = clean(e.selectedOptions[0]?.text, 80); item.options = [...e.options].slice(0, 30).map(o => clean(o.text, 60)); }
    if (['checkbox', 'radio'].includes(item.kind)) item.checked = !!e.checked || e.getAttribute('aria-checked') === 'true';
    if (e.disabled) item.disabled = true;
    if (e.required) item.required = true;
    out.push(item);
  }
  return { title: clean(document.title, 200), text: (document.body ? document.body.innerText : '').replace(/[ \t]+/g, ' ').replace(/\n{2,}/g, '\n').slice(0, 12000), elements: out.slice(0, 400) };
}"""


def card_number(text):
    for run in re.findall(r'(?:\d[ -]?){13,19}', text):
        digits = [int(c) for c in run if c.isdigit()]
        if 13 <= len(digits) <= 19 and sum(d if i % 2 == 0 else (d * 2 - 9 if d > 4 else d * 2) for i, d in enumerate(reversed(digits))) % 10 == 0:
            return True
    return False


def owner_field(element):
    return element['kind'] in ('password', 'file') or bool(OWNER_FIELD.search(element['hint'])) or bool(
        re.search(r'\bcc-|one-time-code|(?:current|new)-password', element['hint']))


def describe(method, url, headers, body):
    """Readable contents of one held request; the digest covers the exact bytes."""
    kind = headers.get('content-type', '')
    mime = kind.split(';')[0].strip().lower()
    out = {'method': method, 'url': url, 'content_type': mime, 'body_bytes': len(body), 'body_sha256': hashlib.sha256(body).hexdigest(),
           'fields': [], 'body': ''}
    if len(body) > BODY:
        raise ValueError('REQUEST_TOO_LARGE')
    if method == 'GET':
        pairs = parse_qsl(urlsplit(url).query, keep_blank_values=True)
    elif not body:
        pairs = []
    elif mime == 'application/x-www-form-urlencoded':
        pairs = parse_qsl(body.decode('utf-8'), keep_blank_values=True, strict_parsing=True, errors='strict')
    elif mime == 'multipart/form-data':
        message = email.parser.BytesParser(policy=email.policy.HTTP).parsebytes(b'Content-Type: ' + kind.encode() + b'\r\n\r\n' + body)
        pairs = []
        for part in message.iter_parts():
            data = part.get_payload(decode=True) or b''
            if part.get_filename() and data:
                raise ValueError('UPLOAD_UNSUPPORTED')
            pairs.append((part.get_param('name', header='content-disposition') or '', data.decode('utf-8')))
        if not pairs:
            raise ValueError('REQUEST_UNREADABLE')
    elif mime in ('application/json', 'text/plain') or mime.endswith('+json'):
        pairs, out['body'] = [], body.decode('utf-8')
    else:
        raise ValueError('REQUEST_UNREADABLE')
    out['fields'] = [{'name': str(k), 'value': str(v)} for k, v in pairs]
    if len(out['fields']) > 100:
        raise ValueError('REQUEST_TOO_LARGE')
    return out


def digest(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


def stop(item, main):
    # 'No content' keeps the page and the filled form; an aborted move would show an error page.
    return item.fulfill(status=204, body='') if main else item.abort()


class Gate:
    """The browser's only way to the outer proxy. Closed, not even a host name gets out.

    Request interception does not see preconnects, whose host name could carry typed text.
    """
    def __init__(self, proxy):
        self.upstream, self.open = (urlsplit(proxy).hostname, urlsplit(proxy).port), True
        self.server = socket.create_server(('127.0.0.1', 0))
        self.url = 'http://127.0.0.1:%d' % self.server.getsockname()[1]
        threading.Thread(target=self.accept, daemon=True).start()

    def accept(self):
        while True:
            try:
                stream = self.server.accept()[0]
            except OSError:
                return
            threading.Thread(target=self.pass_on, args=(stream,), daemon=True).start()

    def pass_on(self, stream):
        try:
            with stream:
                stream.settimeout(10)
                first = stream.recv(8192)
                if not self.open or not first:
                    return
                with socket.create_connection(self.upstream, timeout=10) as out:
                    out.sendall(first)
                    while True:
                        ready = select.select([stream, out], [], [], 60)[0]
                        if not ready:
                            return
                        for source in ready:
                            block = source.recv(65536)
                            if not block:
                                return
                            (out if source is stream else stream).sendall(block)
        except OSError:
            pass

    def close(self):
        self.server.close()


class Screen:
    """The newest picture of the page, handed to viewers by a thread of its own."""
    def __init__(self):
        self.changed, self.number, self.image, self.mode = threading.Condition(), 0, b'', 'browse'

    def show(self, image=None, mode=None):
        with self.changed:
            self.image, self.mode = image or self.image, mode or self.mode
            self.number += 1
            self.changed.notify_all()

    def after(self, number, wait=2):
        """The picture newer than `number`; without one, only the state after a short wait."""
        with self.changed:
            self.changed.wait_for(lambda: self.number != number, wait)
            out = {'state': 'live', 'number': str(self.number), 'control': {'owner': 'owner', 'browse': 'assistant'}.get(self.mode, 'offline')}
            if self.number != number and self.image:
                out.update(image=base64.b64encode(self.image).decode(), width=WIDTH, height=HEIGHT)
            return out

    def serve(self, server):
        while True:
            try:
                stream = server.accept()[0]
            except OSError:
                return
            threading.Thread(target=self.answer, args=(stream,), daemon=True).start()

    def answer(self, stream):
        try:
            with stream, stream.makefile('rwb') as pipe:
                stream.settimeout(10)
                write(pipe, {'schema': SESSION_SCHEMA, **self.after(int(read(pipe)['after']))})
        except (OSError, ValueError, KeyError):
            pass


class Session:
    def __init__(self, playwright, proxy, **extra):
        self.gate, self.screen, self.signed = Gate(proxy), Screen(), False
        self.browser = launch(playwright, self.gate.url, **extra)
        self.context, self.host, self.start = None, '', ''
        self.sent, self.count = set(), 0
        self.fresh()

    def fresh(self):
        if self.context is not None:
            self.context.close()
        self.context, self.page = new_page(self.browser, WIDTH, HEIGHT)
        self.typed, self.held, self.blocked, self.moved = {}, None, 0, False
        self.mode = 'browse'
        self.context.route('**/*', self.route)
        guard_redirects(self.context, self.page, self.refuse, ('Document', 'XHR', 'Fetch'))
        self.page.on('dialog', lambda dialog: dialog.dismiss())
        camera = self.context.new_cdp_session(self.page)

        def pictured(event):
            self.screen.show(base64.b64decode(event['data']))
            camera.send('Page.screencastFrameAck', {'sessionId': event['sessionId']})
        camera.on('Page.screencastFrame', pictured)
        camera.send('Page.startScreencast', {'format': 'jpeg', 'quality': 55, 'maxWidth': WIDTH, 'maxHeight': HEIGHT})

    @property
    def mode(self):
        return self._mode

    @mode.setter
    def mode(self, value):
        self._mode = value
        self.screen.show(mode=value)
        self.gate.open = value in ('browse', 'owner') or (value == 'hold' and not self.typed)

    def close(self):
        self.browser.close()
        self.gate.close()

    def refuse(self, event, target):
        same = same_host(target, self.host)
        if same or self.mode == 'owner' and same is not None:
            return False
        if event.get('resourceType') == 'Document':
            self.moved = True
            return True
        # Page data may come from elsewhere; what the owner sent to this site may not move on.
        return event['request'].get('method') != 'GET' or event['request']['url'].split('#', 1)[0] in self.sent

    def route(self, item):
        request = item.request
        try:
            main = request.is_navigation_request() and request.frame == self.page.main_frame
            framed = request.frame != self.page.main_frame
        except Exception:
            return item.abort()
        self.count += 1
        same = same_host(request.url, self.host)
        if self.mode == 'owner':
            # The owner's own clicks may sign in, also through another public site.
            return item.abort() if same is None else item.continue_()
        if main and not same:
            self.moved = True
        kind = request.resource_type
        allowed = (same is not None and not framed and self.count <= REQUESTS and (same if main else kind in LOADS))
        if self.mode == 'hold' and allowed and same and self.held is None and (main or kind in ('xhr', 'fetch')) and (request.method != 'GET' or self.typed or self.signed):
            self.held = item
            return None
        if allowed and request.method == 'GET' and (self.mode == 'browse' or self.mode == 'hold' and not self.typed and self.held is None):
            return item.continue_()
        self.blocked += 1
        return stop(item, main)

    def settle(self, limit=4000):
        try:
            self.page.wait_for_load_state('domcontentloaded', timeout=12000)
            self.page.wait_for_timeout(300)
            if self.mode == 'browse':
                self.page.wait_for_load_state('networkidle', timeout=limit)
        except Exception:
            pass

    def view(self, state='open'):
        out = {'state': 'moved_to_another_site' if self.moved else state, 'url': self.page.url, 'typed': list(self.typed.values()), 'blocked_requests': self.blocked}
        self.moved, self.blocked = False, 0
        try:
            seen = self.page.evaluate(LOOK)
        except Exception:
            return {**out, 'state': 'page_unavailable'}
        for item in seen['elements']:
            # What the owner entered into such a field stays in the browser.
            if 'value' in item and (owner_field(item) or card_number(item['value'])):
                item['value'] = ''
        self.elements = {e['ref']: e for e in seen['elements']}
        shown = [{**{k: v for k, v in e.items() if k != 'hint'}, **({'owner_only': True} if owner_field(e) else {})} for e in seen['elements'][:ELEMENTS * 3]]
        return {**out, 'title': seen['title'], 'text': seen['text'], 'elements': shown}

    def element(self, ref):
        self.view()
        if ref not in self.elements:
            raise ValueError('ELEMENT_GONE')
        return self.elements[ref], self.page.locator(f'[data-guduu-ref="{ref}"]').first

    def open(self, url):
        if self.host:
            raise ValueError('ALREADY_OPEN')
        self.host, self.start = address(url).netloc, url
        return self.load()

    def load(self):
        try:
            response = self.page.goto(self.start, wait_until='domcontentloaded', timeout=15000)
        except Exception:
            return {'state': 'moved_to_another_site' if self.moved else 'page_unavailable'}
        if response is None or response.status >= 400:
            return {'state': 'page_unavailable', 'http_status': response.status if response else 0}
        self.settle()
        return self.view()

    def act(self, action, ref='', text=''):
        if self.mode == 'owner':
            raise ValueError('OWNER_HAS_CONTROL')
        if self.held is not None and action != 'clear':
            raise ValueError('REQUEST_WAITING')
        if action == 'look':
            return self.view()
        if action == 'scroll':
            self.page.mouse.wheel(0, 900)
        elif action == 'clear':
            # The page may remember typed text anywhere, so start over in an empty profile.
            self.signed = False
            self.fresh()
            return self.load()
        else:
            element, target = self.element(ref)
            if element.get('disabled'):
                raise ValueError('ELEMENT_DISABLED')
            if action in ('type', 'select'):
                if owner_field(element) or card_number(text):
                    return self.view('owner_must_do')
                if len(text) > TYPED:
                    raise ValueError('TEXT_TOO_LONG')
                self.mode = 'quiet'
                self.typed[ref] = {'field': element['name'], 'value': text}
                if action == 'type':
                    target.fill(text, timeout=5000)
                else:
                    target.select_option(label=text, timeout=5000)
            elif action == 'click':
                if OWNER_PRESS.search(element['name']) and element['kind'] != 'link':
                    return self.view('owner_must_do')
                if self.signed and ACCOUNT_PRESS.search(element['name']):
                    return self.view('use_submit')
                target.click(timeout=5000)
            else:
                raise ValueError('INVALID_ACTION')
        self.settle()
        return self.view()

    def owner(self, action, x='', y='', text=''):
        """One action of the owner, who sees the live picture. Only positions and text arrive."""
        if self.held is not None:
            raise ValueError('REQUEST_WAITING')
        if action not in ('take', 'tap', 'text', 'key', 'scroll', 'back') or action == 'key' and text not in KEYS or len(text) > TYPED:
            raise ValueError('INVALID_ACTION')
        at = [int(v) if re.fullmatch('[0-9]{1,4}', v) else -1 for v in (x, y)]
        if action in ('tap', 'scroll') and not (0 <= at[0] < WIDTH and 0 <= at[1] < HEIGHT):
            raise ValueError('INVALID_ACTION')
        if self.mode != 'owner':
            self.signed, self.typed, self.count, self.mode = True, {}, 0, 'owner'
        if action == 'tap':
            self.page.mouse.click(*at)
        elif action == 'text':
            self.page.keyboard.insert_text(text)
        elif action == 'key':
            self.page.keyboard.press(text)
        elif action == 'scroll':
            self.page.mouse.move(*at)
            self.page.mouse.wheel(0, -700 if text == 'up' else 700)
        elif action == 'back':
            self.page.go_back(wait_until='commit', timeout=8000)
        self.page.wait_for_timeout(150)
        return {'state': 'owner_control'}

    def resume(self):
        """The owner approved giving the page back, with whatever sign-in it now has."""
        if self.mode == 'owner':
            self.moved, self.count, self.mode = False, 0, 'browse'
            self.settle()
            if not same_host(self.page.url, self.host):
                return self.load()
        return self.view()

    def submit(self, ref):
        if self.mode == 'owner':
            raise ValueError('OWNER_HAS_CONTROL')
        if self.held is not None:
            raise ValueError('REQUEST_WAITING')
        element, target = self.element(ref)
        if OWNER_PRESS.search(element['name']) or any(owner_field(e) and e['kind'] != 'file' for e in self.elements.values()):
            return self.view('owner_must_do')
        typed = list(self.typed.values())
        picture = self.page.screenshot(type='jpeg', quality=60, timeout=8000)
        before, self.mode = self.mode, 'hold'
        try:
            if element['kind'] in ('text', 'search', 'email', 'tel', 'url', 'number', 'textarea'):
                target.press('Enter', timeout=5000, no_wait_after=True)
            else:
                target.click(timeout=5000, no_wait_after=True)
            end = time.monotonic() + 6
            while self.held is None and time.monotonic() < end:
                self.page.wait_for_timeout(100)
        except Exception:
            if self.held is None:
                self.mode = before
                raise ValueError('CONTROL_UNAVAILABLE') from None
        self.mode = 'quiet' if self.held is not None or self.typed else 'browse'
        if self.held is None:
            self.settle()
            return self.view('nothing_to_send')
        request = self.held.request
        try:
            details = describe(request.method, request.url, request.headers, request.post_data_buffer or b'')
            address(details['url'])
        except (ValueError, UnicodeError):
            self.drop()
            return self.view('request_unsupported')
        self.details = {**details, 'control': element['name'], 'typed': typed}
        return {'state': 'waiting_for_owner', 'request': self.details, 'digest': digest(self.details),
                'picture': {'image': base64.b64encode(picture).decode(), 'sha256': hashlib.sha256(picture).hexdigest(), 'width': WIDTH, 'height': HEIGHT}}

    def drop(self):
        item, self.held = self.held, None
        if item is not None:
            stop(item, item.request.is_navigation_request())

    def send(self, approved):
        if self.held is None or digest(self.details) != approved:
            return {'state': 'not_sent'}
        item, self.held = self.held, None
        answers = []
        self.page.on('response', lambda r: answers.append(r.status) if r.request == item.request else None)
        self.sent.add(item.request.url.split('#', 1)[0])
        self.typed, self.mode = {}, 'browse'
        item.continue_()
        end = time.monotonic() + 15
        while not answers and not self.moved and time.monotonic() < end:
            self.page.wait_for_timeout(100)
        self.settle()
        # A missing answer is not a failure: the site may have processed the request.
        return {**self.view(), 'sent': True, 'http_status': answers[0] if answers else 0}


def perform(session, request):
    op = request.get('op')
    try:
        if op == 'open':
            return session.open(request['url'])
        if op == 'act':
            return session.act(request['action'], request.get('element', ''), request.get('text', ''))
        if op == 'submit':
            return session.submit(request['element'])
        if op == 'send':
            return session.send(request['digest'])
        if op == 'owner':
            return session.owner(request['action'], request['x'], request['y'], request['text'])
        if op == 'resume':
            return session.resume()
        raise ValueError('INVALID_REQUEST')
    except ValueError as exc:
        return {'state': 'refused', 'reason': str(exc)}
    except Exception:
        return {'state': 'sent_unknown' if op == 'send' else 'page_unavailable'}


def main():
    from playwright.sync_api import sync_playwright
    with sync_playwright() as playwright, socket.socket(socket.AF_UNIX) as server, socket.socket(socket.AF_UNIX) as viewers:
        session = Session(playwright, os.environ['RENDER_PROXY'], chromium_sandbox=False)
        viewers.bind(VIEW_PATH)
        viewers.listen(4)
        threading.Thread(target=session.screen.serve, args=(viewers,), daemon=True).start()
        server.bind(PATH)
        server.listen(4)
        end = used = time.monotonic()
        end += LIFE
        while time.monotonic() < min(end, used + IDLE):
            if not select.select([server], [], [], .02)[0]:
                session.page.wait_for_timeout(80)  # Lets the page and its picture go on between steps.
                continue
            stream, used = server.accept()[0], time.monotonic()
            with stream, stream.makefile('rwb') as pipe:
                stream.settimeout(10)
                try:
                    request = read(pipe)
                    if request.get('op') == 'close':
                        break
                    write(pipe, {'schema': SESSION_SCHEMA, **perform(session, request)})
                except (OSError, ValueError):
                    continue
        session.close()


if __name__ == '__main__':
    main()
