# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""One owner-supplied URL per reviewed GET. No session, subresources or automatic redirects."""
import hashlib
import ipaddress
import re
from datetime import datetime, timezone
from html.parser import HTMLParser
from urllib.parse import urljoin, urlsplit, quote

MAX_BYTES = 262144
MAX_ARTICLE_BYTES = 2 * 1024 * 1024
LINK = re.compile(r"""https://[^\s<>"'，。；！？、）】]+""")
HEADERS = {'Accept': 'text/html, text/plain', 'Accept-Encoding': 'identity',
           'User-Agent': 'GuDuu-PageReader/1.0'}


def address(url):
    if not url.isascii() or len(url) > 1500 or any(ord(c) <= 32 or ord(c) == 127 or c == '\\' for c in url):
        raise ValueError('invalid_public_url')
    parts = urlsplit(url)
    if (parts.scheme != 'https' or not parts.hostname or parts.username is not None
            or parts.password is not None or parts.port not in (None, 443) or '%' in parts.netloc or parts.fragment):
        raise ValueError('invalid_public_url')
    return parts


def links(text):
    urls = []
    for match in LINK.finditer(text):
        url = match[0].rstrip('.,;!').split('#',1)[0]
        while url.endswith(')') and url.count(')') > url.count('('):
            url = url[:-1]
        try:
            address(url)
        except ValueError:
            continue
        if url not in urls:
            urls.append(url)
        if len(urls) == 4:
            break
    return urls


class Article(HTMLParser):
    hidden = {'head','header','footer','nav','aside','script','style','form','svg','noscript','template'}
    blocks = {'article','main','div','section','p','li','br','h1','h2','h3','h4','blockquote','tr','pre'}
    void = {'area','base','br','col','embed','hr','img','input','link','meta','param','source','track','wbr'}

    def __init__(self):
        super().__init__()
        self.stack = []
        self.lines = []
        self.article_lines = []
        self.buffer = []
        self.password = False
        self.dates = {}

    def flush(self):
        value = ' '.join(''.join(self.buffer).split())
        if value:
            self.lines.append(value)
            if any(tag in {'main','article'} for tag,_ in self.stack):
                self.article_lines.append(value)
        self.buffer.clear()

    def handle_starttag(self, tag, attrs):
        fields = dict(attrs)
        if tag == 'meta' and any(parent=='head' for parent,_ in self.stack):
            field = {'article:published_time':'published','article:modified_time':'modified'}.get(
                (fields.get('property') or '').lower())
            value = (fields.get('content') or '').strip()
            if field and re.fullmatch(r'\d{4}-\d{2}-\d{2}(?:[Tt ][0-9:.+Zz-]{5,32})?',value):
                try:
                    datetime.fromisoformat(value.upper().replace('Z','+00:00'))
                except ValueError:
                    pass
                else:
                    values = self.dates.setdefault(field,set())
                    if len(values)<2:
                        values.add(value)
        if tag == 'input' and (fields.get('type') or '').lower() == 'password':
            self.password = True
        if tag in self.blocks or tag in self.hidden:
            self.flush()
        if len(self.stack) >= 256:
            raise ValueError('document_too_deep')
        if tag not in self.void:
            self.stack.append((tag, tag in self.hidden or 'hidden' in fields or fields.get('aria-hidden') == 'true' or bool(self.stack and self.stack[-1][1])))
        if tag in {'td','th'}:
            self.buffer.append(' ')

    def handle_endtag(self, tag):
        if tag in self.blocks:
            self.flush()
        if tag not in self.void:
            for i in range(len(self.stack)-1,-1,-1):
                if self.stack[i][0] == tag:
                    del self.stack[i:]
                    break

    def handle_data(self, data):
        if not self.stack or not self.stack[-1][1]:
            self.buffer.append(data)


PUBLICATION_LABEL = re.compile(r'^(?:published(?: on)?|publication date|date published|[\u53d1發][\u5e03佈]日期|發布日期)\s*[:：]?\s*(.*)$', re.I)


def visible_publication_dates(lines):
    """Require a publication label, not an arbitrary date mentioned in the story."""
    found = {}
    for index, line in enumerate(lines):
        label = PUBLICATION_LABEL.fullmatch(line)
        if not label:
            continue
        date_index = index if label[1] else index + 1
        if date_index >= len(lines):
            continue
        value = (label[1] or lines[date_index]).strip()
        if len(value) > 40:
            continue
        for fmt in ('%B %d, %Y', '%b %d, %Y', '%d %B %Y', '%Y-%m-%d', '%Y年%m月%d日'):
            try:
                day = datetime.strptime(value, fmt).date().isoformat()
            except ValueError:
                continue
            found.setdefault(day, date_index)
            break
    return found


def reconcile_dates(dates, lines):
    visible = visible_publication_dates(lines)
    if not visible:
        return dates
    dates['visible_published'] = sorted(visible)[:2]
    metadata = dates.get('published', [])
    if metadata:
        dates['metadata_published'] = metadata
    dates['published'] = dates['visible_published']
    if len(visible) > 1 or (metadata and {v[:10] for v in metadata} != set(visible)):
        dates['publication_conflict'] = True
    dates['publication_paragraphs'] = [f'P{visible[v]+1}' for v in dates['published'] if visible[v]<80]
    return dates


def extract(raw, mime, charset):
    try:
        content = raw.decode(charset or 'utf-8-sig')
    except (UnicodeError, LookupError):
        return 'unsupported_encoding', [], {}
    if mime == 'text/html':
        parser = Article()
        parser.feed(content)
        parser.close()
        parser.flush()
        if parser.password or (len(' '.join(parser.lines)) < 500 and re.search(
                r'sign in to (?:continue|read)|log in to (?:continue|read)|登[\u5f55錄][\u540e後][才可]*\u9605\u8bfb|登入後[才可]*閱讀',
                ' '.join(parser.lines),re.I)):
            return 'login_required', [], {}
        lines = parser.article_lines or parser.lines
    else:
        lines = [line.strip() for line in content.splitlines() if line.strip()]
    dates = {k:sorted(values) for k,values in parser.dates.items()} if mime=='text/html' else {}
    if mime == 'text/html':
        reconcile_dates(dates, lines)
    return ('read' if lines else 'no_readable_text'), lines, dates


def citation_key(source, digest):
    return hashlib.sha256((source+'\0'+digest).encode()).hexdigest()[:16]


def citation_excerpt(text):
    """Text fragments must end at a word boundary for browsers to locate them."""
    limit = 160
    if len(text) <= limit or text[limit].isspace():
        return text[:limit].rstrip(), True
    # Whitespace delimits words in prose; CJK commonly uses sentence punctuation.
    boundaries = list(re.finditer(r'\s+|(?<=[。！？；])', text[:limit+1]))
    if boundaries:
        return text[:boundaries[-1].start()].rstrip(), True
    # Keep an uninterrupted identifier intact. A full 480-character excerpt
    # may itself have been clipped by extraction; in that case link to the page.
    if len(text) < 480:
        return text, True
    return text[:limit], False


def coverage(urls, results):
    """Read saved snapshots only. Reading a mirror does not corroborate its claims."""
    snapshots = {record['payload']['source']:record['payload'] for key,record in results.items()
                 if key.startswith('page:') and record.get('payload',{}).get('source')}
    rows = []
    hashes = {}
    for number,url in enumerate(urls,1):
        page = snapshots.get(url,{})
        row = {'source_number':number,'status':page.get('status','not_read')}
        if row['status']=='read':
            row.update(citation_key=page['citation_key'],read_at=page['read_at'],
                       source_dates=page.get('source_dates',{}))
            digest = page['sha256']
            if digest in hashes:
                row['identical_to'] = hashes[digest]
            else:
                hashes[digest] = number
        rows.append(row)
    return rows


def cite(reply, results, urls=()):
    """Resolve references exclusively against passages saved on the active owner turn."""
    evidence = {}
    for key, record in results.items():
        page = record.get('payload',{})
        if not key.startswith('page:') or page.get('status') != 'read':
            continue
        for paragraph in page['paragraphs']:
            reference = page['citation_key']+':'+paragraph['id']
            evidence[reference] = (page,paragraph)
    discovered=any(k.startswith('discovery:') for k in results)
    if discovered and not evidence:
        states=', '.join(r['payload'].get('status','unavailable') for k,r in results.items() if k.startswith('discovery:'))
        return 'No verified source passages were retrieved. Search: '+states
    def reference(item):
        page,paragraph = item
        excerpt, link_to_text = citation_excerpt(paragraph['text'])
        literal = re.sub(r'([^\w\s])',r'\\\1',excerpt)
        href = page['source']
        if link_to_text:
            href += '#:~:text='+quote(excerpt,safe='')
        return f"[{paragraph['id']}](<{href}>) “{literal}” ({page['read_at']})"

    markers = re.compile(r'\[\[web:([^\]\n]{1,80})\]\]')
    cited = markers.findall(reply)
    blocked = [r['payload'] for k,r in results.items() if k.startswith('page:')
               and r.get('payload',{}).get('status') != 'read']
    comparison = coverage(urls,results) if len(urls)>1 else []
    covered = {ref.split(':')[0] for ref in cited if ref in evidence}
    partial = any(row['status']!='read' or row.get('citation_key') not in covered
                  or 'identical_to' in row for row in comparison)
    if evidence:
        if discovered and len({page['source'] for page,_ in evidence.values()})<2:
            partial=True
        if partial or (comparison and re.search(r'\]\s*\(|<[^>]+://',reply)) or not cited or any(key not in evidence for key in cited) or re.search(r'https?://',reply,re.I):
            # Without valid references, return actual source excerpts only.
            items = list(evidence.values())[:3]
            if comparison:
                items = [next(item for item in evidence.values() if item[0]['citation_key']==row['citation_key'])
                         for row in comparison if row['status']=='read' and 'identical_to' not in row]
            reply = '\n\n'.join(reference(item) for item in items)
        else:
            reply = markers.sub(lambda m:reference(evidence[m[1]]),reply)
    elif blocked:
        reply = ''
    else:
        return markers.sub('[?]',reply)
    for page in blocked:
        reply += f"\n\n{page['status']} · <{page['source']}> · {page['read_at']}"
        if page.get('status')=='redirect_requires_new_link':
            reply += f" → <{page['location']}>"
    if not comparison and any(page.get('source_dates',{}).get('publication_conflict') for page,_ in evidence.values()):
        comparison = coverage(list(dict.fromkeys(page['source'] for page,_ in evidence.values())), results)
    if comparison:
        def summary(row):
            state = f"= S{row['identical_to']}" if 'identical_to' in row else row['status']
            dates = row.get('source_dates',{})
            for kind in ('published','modified'):
                if dates.get(kind):
                    state += ' · '+kind+' '+' / '.join(dates[kind])
            if dates.get('publication_conflict'):
                state += ' · publication date conflict · page label ' + ' / '.join(dates['visible_published'])
                if dates.get('metadata_published'):
                    state += ' · metadata ' + ' / '.join(dates['metadata_published'])
            return f"S{row['source_number']}: {state}"
        reply += '\n\n'+'\n'.join(summary(row) for row in comparison)
    return reply.strip()


def public_ip(value):
    ip = ipaddress.ip_address(value)
    return (ip.is_global and not ip.is_multicast and not ip.is_reserved and
            not (ip.version == 6 and (ip.ipv4_mapped or ip.sixtofour or ip.teredo or
                                      ip in ipaddress.ip_network('64:ff9b::/96'))))


# What a render may do beyond one GET. Shown on the confirmation card; the gateway accepts only this.
BROWSER = {'runs_page_scripts': True, 'contacts_other_sites_used_by_the_page': True, 'signed_in': False,
           'submits_forms': False, 'downloads_files': False}


def review(actor, task, url, rendered=False):
    admit(actor, task, url, {'operation':'render_public_page','method':'GET','url':url,'browser':dict(BROWSER)} if rendered else
          {'operation':'read_public_page','method':'GET','url':url,'headers':{**HEADERS,'Host':address(url).netloc}})


def admit(actor, task, url, payload):
    """Pause for this exact card on the paired device, then use the approval once."""
    from guduu_personal.privacy import privacy_boundary as boundary
    from guduu_personal.privacy import privacy_tasks
    from guduu_personal.privacy import privacy_pairing
    from guduu_personal.billing import task_budget
    context = task_budget._context.get()
    if not (boundary.required() and privacy_pairing.required() and context and context[1:] == (actor,task)
            and not task_budget.background_scope.get()):
        raise ValueError('paired_privacy_review_required')
    scope = hashlib.sha256((str(context[0].ROOT)+'\0'+actor).encode()).hexdigest()
    if boundary._scope.get() != scope:
        raise ValueError('paired_privacy_review_required')
    envelope = {'schema':'sovereign-egress-v1','target':url,'payload':payload,
                'scope':hashlib.sha256(('public-page-v1\0'+scope+'\0'+task).encode()).hexdigest()}
    card = privacy_tasks.preflight_body(envelope,media=False)
    task_budget.ensure_dispatch()
    receipt = boundary.gateway('consume',envelope)
    if (receipt.get('id') != card['id'] or receipt.get('digest') != card['digest'] or
            receipt.get('payload') != payload or card['payload'] != payload):
        raise RuntimeError('LOCAL_PRIVACY_RECEIPT_INVALID')


def read_response(response,url):
    status = response.status
    if status in (301,302,303,307,308):
        location = response.getheader('Location')
        if location:
            try:
                target = urljoin(url,location)
                if address(target).netloc == address(url).netloc:
                    return {'status':'redirect_requires_new_link','location':target}
            except ValueError:
                pass
        return {'status':'redirect_blocked'}
    if status != 200:
        return {'status':{401:'login_required',403:'access_denied',407:'access_denied'}.get(status,'page_unavailable'),'http_status':status}
    mime = response.headers.get_content_type()
    from guduu_personal.search import public_source_discovery as discovery
    provider=discovery.provider_for(url)
    index = discovery.index_type(url)
    supported=('application/json',) if index=='nasa' else ('application/xml','text/xml') if index=='noaa' else ('application/rss+xml','application/xml','text/xml') if provider=='bing' else ('text/plain','text/html')
    if not response.getheader('Content-Type') or mime not in supported or response.getheader('Content-Encoding','identity').lower() != 'identity':
        return {'status':'unsupported_format'}
    limit = MAX_ARTICLE_BYTES if index or (mime == 'text/html' and not provider) else MAX_BYTES
    raw = response.read(limit+1)
    if len(raw) > limit:
        return {'status':'page_too_large'}
    if index:
        return discovery.index_listing(raw,index)
    if provider:
        return discovery.listing(raw,response.headers.get_content_charset(),provider)
    return article(raw,mime,response.headers.get_content_charset())


def article(raw,mime,charset):
    status, lines, dates = extract(raw,mime,charset)
    if status != 'read':
        return {'status':status}
    return {'status':'read','source_dates':dates,'sha256':hashlib.sha256(raw).hexdigest(),'paragraph_count':len(lines),
            'excerpted':len(lines)>80 or any(len(line)>480 for line in lines[:80]),
            'paragraphs':[{'id':f'P{i}','text':line[:480]} for i,line in enumerate(lines[:80],1)]}


def thin(page):
    """A plain read got no usable text, which is typical of pages built by scripts."""
    return (page.get('status') == 'no_readable_text' or page.get('status') == 'read'
            and page.get('paragraph_count', 99) <= 20 and sum(len(p['text']) for p in page['paragraphs']) < 600)


def read(actor,task,url,rendered=False):
    address(url)
    from guduu_personal.privacy import privacy_boundary
    result = (privacy_boundary.render_public_page if rendered else privacy_boundary.read_public_page)(actor,task,url)
    if result.get('status') == 'read':
        result['citation_key'] = citation_key(url,result['sha256'])
    return dict(result,source=url,read_at=datetime.now(timezone.utc).isoformat(timespec='seconds'))
