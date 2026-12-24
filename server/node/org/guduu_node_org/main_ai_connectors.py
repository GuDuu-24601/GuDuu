# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Main AI connector catalog and encrypted account-level connections.

Read-only P0 connectors: IMAP mail (Gmail, Outlook), GitHub (token), a custom
MCP server (``tools/list`` probe) and RSS/Atom feeds. Every other catalog
entry is ``planned`` and cannot be connected, so clients keep it grey.

Security invariants:
- Secrets are sealed with AES-GCM bound to (namespace, server, actor,
  connector) and never returned. Editing a connection requires the secret
  again, so stored credentials can never be redirected to a new host.
- Saving does not claim verification: ``last_checked_at`` stays null until a
  live check succeeds.
- Outbound calls use TLS, short timeouts and bounded reads, never proxies or
  redirects, and refuse hosts that resolve to non-public addresses.
- Sending mail is not offered here: no client binds a confirmation to the
  exact message yet, so it answers ``ACTION_UNAVAILABLE``.
"""
import email
from email.header import decode_header
import imaplib
import ipaddress
import json
import re
import socket
import ssl
from urllib.parse import urlsplit
from urllib.request import Request, ProxyHandler, build_opener
from sqlalchemy import delete, inspect, select

from .main_ai_control_schema import connectors
from .main_ai_escalations import ControlBase, upsert
from .service import OrgError
from .workspace import NoRedirect


def _planned(service_id, name, capability='connector.mcp'):
    return dict(id=service_id, name=name, capability=capability, supported=False)


def _field(key, label, *, required=False, secret=False):
    return dict(key=key, label=label, required=required, secret=secret)


def _mail(service_id, name, imap_host, smtp_host, smtp_port, address_label):
    return dict(id=service_id, name=name, capability='connector.email', supported=True, auth_kind='imap',
                default_host=imap_host, default_port=993, default_smtp_host=smtp_host, default_smtp_port=smtp_port,
                fields=[_field('email', address_label, required=True), _field('imap_host', 'IMAP host'),
                        _field('smtp_host', 'SMTP host (for confirmed replies)'),
                        _field('folder', 'Mailbox folder (default INBOX)'),
                        _field('password', 'App password', required=True, secret=True)])


CONNECTOR_CATEGORIES = [
    dict(id='files', icon='folder', title='Files & cloud storage', purpose='Search, read, and organize authorized files.',
         services=[_planned('google_drive', 'Google Drive'), _planned('onedrive', 'OneDrive'),
                   _planned('dropbox', 'Dropbox'), _planned('box', 'Box'), _planned('icloud_drive', 'iCloud Drive')]),
    dict(id='knowledge', icon='doc.text', title='Documents & knowledge',
         purpose='Find notes, reference documents, and team knowledge.',
         services=[_planned('notion', 'Notion'), _planned('google_docs', 'Google Docs'),
                   _planned('microsoft_365', 'Microsoft 365'), _planned('obsidian', 'Obsidian'),
                   _planned('confluence', 'Confluence')]),
    dict(id='development', icon='code', title='Development & code',
         purpose='Read repositories, issues, pull requests, and CI checks.',
         services=[dict(id='github', name='GitHub', capability='connector.github', supported=True, auth_kind='token',
                        fields=[_field('default_repo', 'Default repository (owner/repo)'),
                                _field('token', 'Personal access token (read-only recommended)', required=True,
                                       secret=True)]),
                   _planned('gitlab', 'GitLab', 'connector.github'), _planned('bitbucket', 'Bitbucket', 'connector.github')]),
    dict(id='projects', icon='checklist', title='Projects & tasks',
         purpose='Review tasks and progress; update after confirmation.',
         services=[_planned('linear', 'Linear'), _planned('jira', 'Jira'), _planned('asana', 'Asana'),
                   _planned('trello', 'Trello'), _planned('clickup', 'ClickUp')]),
    dict(id='messages', icon='messages', title='Messages & teams',
         purpose='Search authorized conversations and summarize action items.',
         services=[_planned('slack', 'Slack'), _planned('microsoft_teams', 'Microsoft Teams'),
                   _planned('discord', 'Discord'), _planned('telegram', 'Telegram'),
                   _planned('feishu_lark', 'Feishu / Lark'), _planned('dingtalk', 'DingTalk'), _planned('wecom', 'WeCom')]),
    dict(id='mail', icon='envelope', title='Email',
         purpose='Monitor inbox mail, summarize urgent threads, and draft replies.',
         services=[_mail('gmail', 'Gmail', 'imap.gmail.com', 'smtp.gmail.com', 465, 'Gmail address'),
                   _mail('outlook_mail', 'Outlook Mail', 'outlook.office365.com', 'smtp.office365.com', 587,
                         'Outlook email address')]),
    dict(id='calendar', icon='calendar', title='Calendar & meetings',
         purpose='Review events, find free time, and coordinate meetings.',
         services=[_planned('google_calendar', 'Google Calendar'), _planned('outlook_calendar', 'Outlook Calendar'),
                   _planned('apple_calendar', 'Apple Calendar')]),
    dict(id='custom', icon='protocol', title='Custom & open protocols',
         purpose='Connect your own MCP servers, storage, and subscribed feeds.',
         services=[dict(id='mcp_server', name='MCP Server', capability='connector.mcp', supported=True,
                        auth_kind='https_rpc',
                        fields=[_field('endpoint_url', 'HTTPS MCP endpoint URL', required=True),
                                _field('label', 'Server display name'),
                                _field('api_key', 'Bearer token / API key (optional)', secret=True)]),
                   _planned('webdav', 'WebDAV'),
                   dict(id='rss_atom', name='RSS / Atom', capability='supervisor.watch', supported=True,
                        auth_kind='feed_url',
                        fields=[_field('feed_url', 'HTTPS RSS or Atom feed URL', required=True),
                                _field('label', 'Feed title')])]),
]
SERVICES = {svc['id']: svc for cat in CONNECTOR_CATEGORIES for svc in cat['services']}
MAIL_CONNECTORS = ('gmail', 'outlook_mail')

_REPO = re.compile(r'[A-Za-z0-9_.-]{1,100}/[A-Za-z0-9_.-]{1,100}')
_EMAIL = re.compile(r'[^@\s\x00]+@[^@\s\x00]+\.[^@\s\x00]+')
_HOST = re.compile(r'(?=.{3,253}$)[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)+')
USER_AGENT = 'GuDuu-MainAI/1.0'


def _public_name(host):
    """Syntactic check: a DNS name, never a literal IP or local-only suffix."""
    host = host.strip().lower().rstrip('.') if isinstance(host, str) else ''
    try:
        ipaddress.ip_address(host.strip('[]'))
        literal = True
    except ValueError:
        literal = False
    if (literal or not _HOST.fullmatch(host) or host == 'localhost' or
            host.endswith(('.local', '.internal', '.localhost', '.lan', '.home.arpa'))):
        raise OrgError('INVALID_REQUEST')
    return host


def _https_url(url):
    if not isinstance(url, str) or len(url) > 600 or '\x00' in url:
        raise OrgError('INVALID_REQUEST')
    cleaned = url.strip()
    parts = urlsplit(cleaned)
    if parts.scheme != 'https' or not parts.hostname or parts.username or parts.password or parts.fragment:
        raise OrgError('INVALID_REQUEST')
    _public_name(parts.hostname)
    if parts.port not in (None, 443):
        raise OrgError('INVALID_REQUEST')
    return cleaned


def _resolve_public(host, port):
    """Refuse hosts that resolve to private, loopback, link-local or reserved addresses."""
    try:
        infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except OSError:
        raise OrgError('CONNECTOR_CHECK_FAILED', 502) from None
    if not infos or any(not ipaddress.ip_address(info[4][0].split('%')[0]).is_global for info in infos):
        raise OrgError('CONNECTOR_CHECK_FAILED', 502)


def _http(url, *, data=None, headers=None, limit):
    host = urlsplit(url).hostname
    _resolve_public(host, 443)
    request = Request(url, data=data, headers={'User-Agent': USER_AGENT, **(headers or {})},
                      method='POST' if data is not None else 'GET')
    with build_opener(ProxyHandler({}), NoRedirect()).open(request, timeout=10) as response:
        raw = response.read(limit + 1)
    if len(raw) > limit:
        raise OrgError('CONNECTOR_CHECK_FAILED', 502)
    return raw


def _header(value):
    parts = []
    for chunk, charset in decode_header(value or ''):
        parts.append(chunk.decode(charset or 'utf-8', errors='replace') if isinstance(chunk, bytes) else str(chunk))
    return ''.join(parts).strip()


def fetch_imap_unseen(config, secret, *, limit=5):
    """Header-only, read-only peek; messages are never marked as seen."""
    _resolve_public(config['imap_host'], config['imap_port'])
    with imaplib.IMAP4_SSL(config['imap_host'], config['imap_port'], ssl_context=ssl.create_default_context(),
                           timeout=10) as client:
        client.login(config['email'], secret['password'])
        if client.select(config.get('folder') or 'INBOX', readonly=True)[0] != 'OK':
            return []
        status, data = client.search(None, 'UNSEEN')
        if status != 'OK' or not data or not data[0]:
            return []
        results = []
        for msg_id in reversed(data[0].split()[-limit:]):
            status, msg = client.fetch(msg_id, '(BODY.PEEK[HEADER.FIELDS (FROM SUBJECT DATE MESSAGE-ID)])')
            if status != 'OK' or not msg or not isinstance(msg[0], tuple):
                continue
            parsed = email.message_from_bytes(msg[0][1][:16384])
            ref = _header(parsed.get('Message-ID')) or msg_id.decode('ascii', errors='ignore')
            results.append(dict(category='email', priority='action_needed',
                                title=(_header(parsed.get('Subject')) or '(No subject)')[:180],
                                summary=('From: ' + (_header(parsed.get('From')) or 'Unknown sender'))[:400],
                                external_ref=f"imap:{config['email']}:{ref}"[:160], source_label=config['email'],
                                recommended_action='Review email in Main AI and decide whether to draft a reply.'))
        return results


def fetch_github_summary(config, secret, *, repo=None):
    target = (repo or config.get('default_repo') or '').strip()
    headers = {'Authorization': 'Bearer ' + secret['token'], 'Accept': 'application/vnd.github+json'}
    if target:
        if not _REPO.fullmatch(target):
            raise OrgError('INVALID_REQUEST')
        items = json.loads(_http(f'https://api.github.com/repos/{target}/issues?state=open&per_page=5',
                                 headers=headers, limit=200_000))
        items = [it for it in items if isinstance(it, dict)][:5] if isinstance(items, list) else []
        lines = [f"#{it.get('number')}: {str(it.get('title') or '')[:120]} "
                 f"({'PR' if 'pull_request' in it else 'Issue'})" for it in items]
        summary = f'GitHub {target}: {len(lines)} open issue/PR(s)' + ('\n' + '\n'.join(lines) if lines else ' (none open).')
        return dict(repo=target, items=items, summary=summary)
    user = json.loads(_http('https://api.github.com/user', headers=headers, limit=50_000))
    login = str(user.get('login') or 'connected')[:100] if isinstance(user, dict) else 'connected'
    return dict(login=login, items=[], summary=f'GitHub connected as @{login}.')


def probe_mcp_server(config, secret):
    headers = {'Content-Type': 'application/json', 'Accept': 'application/json'}
    if secret.get('api_key'):
        headers['Authorization'] = 'Bearer ' + secret['api_key']
    body = json.dumps({'jsonrpc': '2.0', 'id': 1, 'method': 'tools/list', 'params': {}}).encode()
    payload = json.loads(_http(_https_url(config['endpoint_url']), data=body, headers=headers, limit=200_000))
    result = payload.get('result') if isinstance(payload, dict) else None
    tools = [str(t['name'])[:100] for t in ((result or {}).get('tools') or [])
             if isinstance(t, dict) and t.get('name')] if isinstance(result, dict) else []
    return dict(tools=tools[:30], summary=f'MCP server reachable ({len(tools)} tool(s) discovered).')


def fetch_rss_items(config, *, limit=5):
    import xml.etree.ElementTree as ET
    raw = _http(_https_url(config['feed_url']), limit=250_000)
    if b'<!DOCTYPE' in raw.upper() or b'<!ENTITY' in raw.upper():
        raise OrgError('CONNECTOR_CHECK_FAILED', 502)
    root = ET.fromstring(raw)
    atom = '{http://www.w3.org/2005/Atom}'
    entries = []
    for item in (root.findall('.//item') or root.findall(f'.//{atom}entry'))[:limit]:
        title = (item.findtext('title') or item.findtext(f'{atom}title') or '').strip()
        link = (item.findtext('link') or '').strip()
        if not link and item.find(f'{atom}link') is not None:
            link = (item.find(f'{atom}link').attrib.get('href') or '').strip()
        if title:
            entries.append(dict(category='connector', priority='fyi', title=title[:180],
                                summary=(link or config.get('label') or config['feed_url'])[:400],
                                external_ref=f'rss:{link or title}'[:160], source_label=config.get('label') or 'RSS / Atom',
                                recommended_action='Review feed update or discuss with Main AI.'))
    return entries


class MainAIConnectors(ControlBase):
    def __init__(self, service, *, imap_fetcher=None, github_fetcher=None, mcp_prober=None, rss_fetcher=None):
        super().__init__(service)
        self._imap = imap_fetcher or fetch_imap_unseen
        self._github = github_fetcher or fetch_github_summary
        self._mcp = mcp_prober or probe_mcp_server
        self._rss = rss_fetcher or fetch_rss_items

    def available(self):
        return inspect(self.engine).has_table(connectors.name)

    def ensure_available(self):
        if not self.available():
            raise OrgError('CONNECTORS_UNAVAILABLE', 503)

    def _aad(self, actor, connector_id):
        return ['main-ai-connector-v1', self.namespace, self.verifier.server_name, actor, connector_id]

    def _where(self, actor):
        return (connectors.c.namespace == self.namespace, connectors.c.server_name == self.verifier.server_name,
                connectors.c.actor == actor)

    def stored(self, actor):
        if not self.available():
            return {}
        with self.engine.connect() as conn:
            rows = conn.execute(select(connectors).where(
                *self._where(actor), connectors.c.state == 'connected')).mappings().all()
        return {row['connector_id']: self.sealed.open(self._aad(actor, row['connector_id']), row['document'])
                for row in rows if row['connector_id'] in SERVICES}

    def _save(self, actor, connector_id, doc, now):
        sealed = self.sealed.seal(self._aad(actor, connector_id), doc)
        with self.engine.begin() as conn:
            conn.execute(upsert(conn)(connectors).values(
                namespace=self.namespace, server_name=self.verifier.server_name, actor=actor,
                connector_id=connector_id, state='connected', updated_at=now, document=sealed).on_conflict_do_update(
                index_elements=['namespace', 'server_name', 'actor', 'connector_id'],
                set_={'state': 'connected', 'updated_at': now, 'document': sealed}))

    def read_catalog(self, token):
        # Without storage nothing can connect: report unavailable so clients stay grey.
        self.ensure_available()
        actor = self.actor(token)
        stored = self.stored(actor)
        categories, totals = [], dict(total=0, supported=0, connected=0)
        for cat in CONNECTOR_CATEGORIES:
            services = []
            for svc in cat['services']:
                rec = stored.get(svc['id'])
                totals['total'] += 1
                totals['supported'] += bool(svc['supported'])
                totals['connected'] += rec is not None
                services.append(dict(
                    id=svc['id'], name=svc['name'], category_id=cat['id'], capability=svc['capability'],
                    supported=svc['supported'],
                    status='connected' if rec else 'available' if svc['supported'] else 'planned',
                    auth_kind=svc.get('auth_kind'), fields=svc.get('fields', []),
                    public_config=dict(rec['public_config']) if rec else {},
                    last_checked_at=rec.get('last_checked_at') if rec else None,
                    last_summary=rec.get('last_summary', '') if rec else ''))
            categories.append(dict(id=cat['id'], icon=cat['icon'], title=cat['title'], purpose=cat['purpose'],
                                   services=services))
        return dict(actor=actor, total_count=totals['total'], supported_count=totals['supported'],
                    connected_count=totals['connected'], categories=categories)

    @staticmethod
    def _text(value, limit, *, required=False):
        if value is None:
            value = ''
        if not isinstance(value, str) or len(value) > limit or '\x00' in value or '\r' in value or '\n' in value:
            raise OrgError('INVALID_REQUEST')
        value = value.strip()
        if required and not value:
            raise OrgError('INVALID_REQUEST')
        return value

    def validate(self, connector_id, config, secret):
        svc = SERVICES.get(connector_id) if isinstance(connector_id, str) else None
        if not svc or not svc['supported']:
            raise OrgError('CONNECTOR_UNSUPPORTED', 400)
        if type(config) is not dict or type(secret) is not dict:
            raise OrgError('INVALID_REQUEST')
        keys = {f['key'] for f in svc['fields']}
        secret_keys = {f['key'] for f in svc['fields'] if f['secret']}
        if set(config) - (keys - secret_keys) or set(secret) - secret_keys:
            raise OrgError('INVALID_REQUEST')
        kind = svc['auth_kind']
        if kind == 'imap':
            address = self._text(config.get('email'), 254, required=True)
            if not _EMAIL.fullmatch(address):
                raise OrgError('INVALID_REQUEST')
            folder = self._text(config.get('folder'), 80) or 'INBOX'
            return dict(email=address, imap_host=_public_name(self._text(config.get('imap_host'), 253) or svc['default_host']),
                        imap_port=svc['default_port'],
                        smtp_host=_public_name(self._text(config.get('smtp_host'), 253) or svc['default_smtp_host']),
                        smtp_port=svc['default_smtp_port'], folder=folder), dict(
                password=self._text(secret.get('password'), 512, required=True))
        if kind == 'token':
            token = self._text(secret.get('token'), 512, required=True)
            repo = self._text(config.get('default_repo'), 201)
            if len(token) < 8 or (repo and not _REPO.fullmatch(repo)):
                raise OrgError('INVALID_REQUEST')
            return dict(default_repo=repo), dict(token=token)
        if kind == 'https_rpc':
            api_key = self._text(secret.get('api_key'), 512)
            return dict(endpoint_url=_https_url(config.get('endpoint_url')),
                        label=self._text(config.get('label'), 80) or 'MCP Server'), (dict(api_key=api_key) if api_key else {})
        return dict(feed_url=_https_url(config.get('feed_url')),
                    label=self._text(config.get('label'), 80) or 'RSS / Atom'), {}

    def _probe(self, connector_id, config, secret):
        kind = SERVICES[connector_id]['auth_kind']
        try:
            if kind == 'imap':
                return f'Inbox reachable ({len(self._imap(config, secret, limit=3))} unseen message(s) sampled).'
            if kind == 'token':
                return str(self._github(config, secret).get('summary') or 'GitHub connected.')[:400]
            if kind == 'https_rpc':
                return str(self._mcp(config, secret).get('summary') or 'MCP server reachable.')[:400]
            return f'Feed reachable ({len(self._rss(config, limit=3))} entry/entries parsed).'
        except OrgError:
            raise
        except Exception:
            # Provider errors may echo request details; never return them.
            raise OrgError('CONNECTOR_CHECK_FAILED', 502) from None

    def connect(self, token, connector_id, *, config, secret, verify_live=False):
        self.ensure_available()
        if type(verify_live) is not bool:
            raise OrgError('INVALID_REQUEST')
        actor = self.actor(token)
        public, clean_secret = self.validate(connector_id, config, secret)
        now = int(self.c.clock())
        summary = self._probe(connector_id, public, clean_secret) if verify_live else 'Saved; not verified yet.'
        self._save(actor, connector_id, dict(public_config=public, secret=clean_secret,
                                             last_checked_at=now if verify_live else None, last_summary=summary), now)
        return self.read_catalog(token)

    def test_connection(self, token, connector_id):
        self.ensure_available()
        actor = self.actor(token)
        doc = self.stored(actor).get(connector_id)
        if doc is None:
            raise OrgError('NOT_FOUND', 404)
        summary = self._probe(connector_id, doc['public_config'], doc['secret'])
        now = int(self.c.clock())
        # A concurrent disconnect wins: only refresh a row that still exists.
        if connector_id not in self.stored(actor):
            raise OrgError('NOT_FOUND', 404)
        self._save(actor, connector_id, dict(doc, last_checked_at=now, last_summary=summary), now)
        return dict(connector_id=connector_id, ok=True, summary=summary, catalog=self.read_catalog(token))

    def disconnect(self, token, connector_id):
        self.ensure_available()
        if connector_id not in SERVICES:
            raise OrgError('INVALID_REQUEST')
        actor = self.actor(token)
        with self.engine.begin() as conn:
            conn.execute(delete(connectors).where(*self._where(actor), connectors.c.connector_id == connector_id))
        return self.read_catalog(token)

    # ---- Read-only adapters for the supervisor and broker ----

    def supervisor_email_adapter(self, *, room, actor):
        signals = []
        for connector_id, doc in self.stored(actor).items():
            if connector_id in MAIL_CONNECTORS:
                try:
                    signals.extend(self._imap(doc['public_config'], doc['secret'], limit=5))
                except Exception:
                    continue
        return signals

    def supervisor_github_adapter(self, *, room, actor):
        doc = self.stored(actor).get('github')
        if not doc or not doc['public_config'].get('default_repo'):
            return []
        try:
            res = self._github(doc['public_config'], doc['secret'])
        except Exception:
            return []
        repo = res.get('repo', 'GitHub')
        signals = []
        for it in (res.get('items') or [])[:5]:
            title = str(it.get('title') or '').strip()
            if title:
                kind = 'PR' if 'pull_request' in it else 'Issue'
                signals.append(dict(category='connector', priority='action_needed',
                                    title=f"[{repo}] {kind} #{it.get('number')}: {title}"[:180],
                                    summary=str(it.get('html_url') or res.get('summary') or '')[:400],
                                    external_ref=f"github:{repo}:{it.get('number')}", source_label=repo,
                                    recommended_action='Inspect issue/PR with Main AI or dispatch to terminal.'))
        return signals

    def _connected(self, token, *ids):
        stored = self.stored(self.actor(token))
        doc = next((stored[i] for i in ids if i in stored), None)
        if doc is None:
            raise OrgError('CONNECTOR_NOT_CONNECTED', 409)
        return doc

    def _run(self, fn, *args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except OrgError:
            raise
        except Exception:
            raise OrgError('CONNECTOR_CHECK_FAILED', 502) from None

    def github_read(self, token, *, repo=None):
        if repo is not None and (not isinstance(repo, str) or not _REPO.fullmatch(repo)):
            raise OrgError('INVALID_REQUEST')
        doc = self._connected(token, 'github')
        return self._run(self._github, doc['public_config'], doc['secret'], repo=repo)

    def email_check(self, token):
        doc = self._connected(token, *MAIL_CONNECTORS)
        items = self._run(self._imap, doc['public_config'], doc['secret'], limit=5)
        address = doc['public_config']['email']
        if not items:
            return dict(summary=f'Checked {address}: no unread messages.')
        return dict(summary=f'Unread emails in {address} ({len(items)}):\n' +
                    '\n'.join(f"- {it['title']} ({it['summary']})" for it in items))

    def broker_github_executor(self, *, token, room, channel, escalation, params):
        if set(params) - {'repo'}:
            raise OrgError('INVALID_REQUEST')
        res = self.github_read(token, repo=params.get('repo'))
        return dict(summary=str(res['summary']), note='Fetched live via Main AI GitHub connector.')

    def broker_email_executor(self, *, token, room, channel, escalation, params):
        if params.get('operation') == 'send_reply':
            raise OrgError('ACTION_UNAVAILABLE', 409)
        if set(params) - {'operation'} or params.get('operation', 'check_inbox') != 'check_inbox':
            raise OrgError('INVALID_REQUEST')
        return dict(self.email_check(token), note='Checked via Main AI Email connector.')

    def broker_mcp_executor(self, *, token, room, channel, escalation, params):
        if params:
            raise OrgError('INVALID_REQUEST')
        doc = self._connected(token, 'mcp_server')
        res = self._run(self._mcp, doc['public_config'], doc['secret'])
        return dict(summary=str(res['summary']), note='Checked via Main AI MCP connector.')
