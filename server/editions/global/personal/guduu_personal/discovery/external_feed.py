# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Public, fixed-source feed aggregation. No user data is sent to publishers."""
import concurrent.futures
from contextlib import contextmanager
import datetime
import email.utils
import fcntl
import hashlib
import html.parser
import ipaddress
import json
import math
import re
import sqlite3
import time
import urllib.parse
import xml.etree.ElementTree as ET

SOURCES = (
    ('bbc-world','BBC · World','news','https://feeds.bbci.co.uk/news/world/rss.xml'),
    ('bbc-tech','BBC · Technology','news','https://feeds.bbci.co.uk/news/technology/rss.xml'),
    ('hacker-news','Hacker News','social','https://news.ycombinator.com/rss'),
    ('mastodon','Mastodon · mastodon.social','social','https://mastodon.social/api/v1/trends/statuses?limit=12'),
    ('youtube-google','YouTube · Google for Developers','video','https://www.youtube.com/feeds/videos.xml?channel_id=UC_x5XG1OV2P6uZZ5FSM9Ttw'),
    ('youtube-ted','YouTube · TED','video','https://www.youtube.com/feeds/videos.xml?channel_id=UCAuUUnT6oDeKwE6v1NGQxug'),
    ('youtube-nasa','YouTube · NASA','video','https://www.youtube.com/feeds/videos.xml?channel_id=UCLA_DiR1FfKNvjuUpBHmylQ'),
    ('x-public','X · GuDuu 公共資訊','social','https://oem.guduu.co/api/public/x-feed'),
)
TTL = 900
MAX_STALE = 86400
MAX_BYTES = 1500000

class Plain(html.parser.HTMLParser):
    def __init__(self): super().__init__(convert_charrefs=True); self.parts=[]; self.hidden=0
    def handle_starttag(self,tag,attrs):
        if tag in ('script','style'): self.hidden+=1
        elif tag in ('p','br','div'): self.parts.append(' ')
    def handle_endtag(self,tag):
        if tag in ('script','style'): self.hidden=max(0,self.hidden-1)
        elif tag in ('p','div'): self.parts.append(' ')
    def handle_data(self,data):
        if not self.hidden:self.parts.append(data)

def plain(value,limit=220):
    p=Plain();p.feed(str(value or '')[:20000]);return ' '.join(''.join(p.parts).split())[:limit]

def safe_url(value):
    if type(value) is not str or len(value)>2048 or any(ord(c)<33 or c=='\\' for c in value):return ''
    try:
        p=urllib.parse.urlsplit(value)
        if p.scheme!='https' or not p.hostname or p.username or p.password or p.port not in (None,443):return ''
        host=p.hostname.lower()
        if '.' not in host or host.endswith(('.local','.internal','.localhost')):return ''
        try:
            if not ipaddress.ip_address(host).is_global:return ''
        except ValueError:pass
        return value
    except ValueError:return ''

def stamp(value):
    try:
        d=email.utils.parsedate_to_datetime(value)
    except (ValueError,TypeError):
        try:d=datetime.datetime.fromisoformat(str(value).replace('Z','+00:00'))
        except (ValueError,TypeError):return None
    if d.tzinfo is None:d=d.replace(tzinfo=datetime.timezone.utc)
    return d.timestamp()

def images(values):
    result=[];seen=set()
    for value in values[:40]:
        url=safe_url(value.get('url',''))
        if url and url not in seen:
            seen.add(url);result.append(dict(url=url,alt=plain(value.get('alt'),240)))
        if len(result)==4:break
    return result

def story(source,title,summary,url,published,author='',media=None):
    ident,name,kind,_=source;url=safe_url(url);title=plain(title,240)
    if not url or not title:return None
    summary_text=plain(summary,20000)
    if len(summary_text)>220:
        cut=summary_text.rfind(' ',0,220)
        summary_text=summary_text[:cut if cut>100 else 219]+'…'
    return dict(format=3,images=images(media or []),id=hashlib.sha256((ident+'|'+url).encode()).hexdigest(),source_id=ident,source=name,kind=kind,title=title,summary=summary_text,url=url,published=published,author=plain(author,80))

def parse(source,raw):
    result=[]
    if source[0]=='x-public':
        value=json.loads(raw)
        if not isinstance(value,dict) or not isinstance(value.get('items'),list):raise ValueError('Invalid X public feed')
        checked=value.get('checked_at')
        if type(checked) not in (int,float) or not math.isfinite(checked) or checked<=0:raise ValueError('Invalid X feed timestamp')
        for v in value['items'][:100]:
            if not isinstance(v,dict):continue
            url=v.get('url','')
            if not isinstance(url,str) or not re.fullmatch(r'https://x\.com/[A-Za-z0-9_]{1,15}/status/[0-9]{1,19}',url):continue
            published=v.get('published')
            if type(published) not in (int,float) or not math.isfinite(published) or published<=0:continue
            item=story(source,v.get('title'),v.get('summary'),url,published,v.get('author'),v.get('images',[]))
            if item:
                item['language']=plain(v.get('language'),8)
                item['expires_at']=min(published+86400,checked+TTL)
                result.append(item)
        return result
    elif source[0].startswith('youtube-'):
        if b'<!DOCTYPE' in raw.upper() or b'<!ENTITY' in raw.upper():raise ValueError('Unsupported XML')
        root=ET.fromstring(raw)
        ns={'a':'http://www.w3.org/2005/Atom','yt':'http://www.youtube.com/xml/schemas/2015','m':'http://search.yahoo.com/mrss/'}
        if root.tag!='{http://www.w3.org/2005/Atom}feed':raise ValueError('Invalid video feed')
        expected=urllib.parse.parse_qs(urllib.parse.urlsplit(source[3]).query).get('channel_id',[''])[0]
        if root.findtext('yt:channelId',namespaces=ns) not in (expected,expected.removeprefix('UC')):raise ValueError('Unexpected channel')
        for v in root.findall('a:entry',ns)[:40]:
            vid=v.findtext('yt:videoId',default='',namespaces=ns)
            if not re.fullmatch(r'[A-Za-z0-9_-]{11}',vid):continue
            item=story(source,v.findtext('a:title',namespaces=ns),v.findtext('m:group/m:description',namespaces=ns),'https://www.youtube.com/watch?v='+vid,stamp(v.findtext('a:published',namespaces=ns)),v.findtext('a:author/a:name',namespaces=ns))
            if item:result.append(item)
    elif source[0]=='mastodon':
        values=json.loads(raw)
        if not isinstance(values,list):raise ValueError('Invalid social response')
        for v in values[:40]:
            if not isinstance(v,dict) or v.get('visibility')!='public' or v.get('sensitive') or v.get('spoiler_text') or v.get('reblog'):continue
            text=plain(v.get('content'),400)
            account=v.get('account') or {}
            split=text.rfind(' ',0,121) if len(text)>120 else len(text)
            if split<60:split=min(120,len(text))
            item=story(source,text[:split],text[split:],v.get('url'),stamp(v.get('created_at')),account.get('display_name') or account.get('acct'))
            if item:
                attachments=v.get('media_attachments') or []
                item['images']=images([dict(url=m.get('preview_url') or m.get('url'),alt=m.get('description')) for m in attachments if isinstance(m,dict) and m.get('type')=='image'])
                result.append(item)
    else:
        if b'<!DOCTYPE' in raw.upper() or b'<!ENTITY' in raw.upper():raise ValueError('Unsupported XML')
        root=ET.fromstring(raw)
        for v in root.findall('./channel/item')[:40]:
            item=story(source,v.findtext('title'),'' if source[0]=='hacker-news' else v.findtext('description'),v.findtext('link'),stamp(v.findtext('pubDate')))
            if item:
                media=[]
                for m in v.iter():
                    if m.tag in ('{http://search.yahoo.com/mrss/}thumbnail','{http://search.yahoo.com/mrss/}content') and (m.get('medium')=='image' or m.get('type','').startswith('image/') or m.tag.endswith('thumbnail')):
                        media.append(dict(url=m.get('url'),alt=m.findtext('{http://search.yahoo.com/mrss/}description')))
                    elif m.tag=='enclosure' and m.get('type','').startswith('image/'):
                        media.append(dict(url=m.get('url')))
                item['images']=images(media)
                result.append(item)
    unique={v['id']:v for v in result}
    return list(unique.values())[:12]

HEADERS = {'User-Agent':'GuDuuFeed/1.0','Accept':'application/rss+xml, application/json, text/xml'}

def protect(request):
    """Pass only a plain read of one listed public address; everything else returns None.

    The request is rebuilt from constants, so no account, query, cookie or caller header
    can travel with it. Interest searches carry the owner's topics and are not covered.
    """
    url=str(request.url)
    if request.method!='GET' or url not in {source[3] for source in SOURCES}:return None
    if request.content or set(request.extensions)-{'timeout'}:return None
    return type(request)('GET',url,headers=HEADERS,extensions=request.extensions)

def fetch(source):
    from guduu_personal.privacy import privacy_http as httpx
    # Fixed HTTPS endpoints only. Never fetch article URLs, redirects, or user input.
    start=time.monotonic();data=bytearray()
    with httpx.Client(timeout=6,follow_redirects=False,trust_env=False) as client:
        with client.stream('GET',source[3],headers=HEADERS) as r:
            r.raise_for_status()
            if r.is_redirect:raise ValueError('Redirect blocked')
            for chunk in r.iter_bytes():
                data.extend(chunk)
                if len(data)>MAX_BYTES or time.monotonic()-start>10:raise ValueError('Feed limit')
    return parse(source,bytes(data))

@contextmanager
def connect(root):
    c=sqlite3.connect(root/'external-feed.sqlite3',timeout=2);c.row_factory=sqlite3.Row
    c.execute('CREATE TABLE IF NOT EXISTS sources (id TEXT PRIMARY KEY,items TEXT NOT NULL,updated REAL NOT NULL,retry REAL NOT NULL,error INTEGER NOT NULL)')
    try:
        with c: yield c
    finally:c.close()

def aggregate(root,fetcher=fetch,now=None):
    now=time.time() if now is None else now
    with connect(root) as c: existing={r['id']:dict(r) for r in c.execute('SELECT * FROM sources')}
    def due_source(s):
        row=existing.get(s[0])
        return not row or row['retry']<=now or (not row['error'] and any(i.get('format')!=3 for i in json.loads(row['items'])))
    due=[s for s in SOURCES if due_source(s)]
    if due:
        with (root/'external-feed.lock').open('a') as lock:
            try:fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
            except BlockingIOError:due=[]
            if due:
                # Recheck after acquiring the cross-worker lease.
                with connect(root) as c:existing={r['id']:dict(r) for r in c.execute('SELECT * FROM sources')}
                due=[s for s in due if due_source(s)]
                def pull(s):
                    try:return s[0],fetcher(s),False
                    except Exception:return s[0],None,True
                with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
                    for ident,items,error in pool.map(pull,due):
                        previous=existing.get(ident,{})
                        row=dict(id=ident,items=json.dumps(items) if not error else previous.get('items','[]'),updated=now if not error else previous.get('updated',0),retry=now+(120 if error else TTL),error=int(error))
                        with connect(root) as c:c.execute('INSERT OR REPLACE INTO sources VALUES (:id,:items,:updated,:retry,:error)',row)
                        existing[ident]=row
    items=[];statuses=[];seen=set()
    for source in SOURCES:
        row=existing.get(source[0]);fresh=row and row['updated']>0 and now-row['updated']<=(TTL if source[0]=='x-public' else MAX_STALE)
        state='unavailable' if not fresh else ('stale' if row['error'] or now-row['updated']>TTL else 'ready')
        statuses.append(dict(id=source[0],name=source[1],kind=source[2],status=state,updated=row['updated'] if row else 0))
        if fresh:
            for item in json.loads(row['items']):
                if item['url'] in seen:continue
                seen.add(item['url']);items.append(item|{'stale':state=='stale'})
    items.sort(key=lambda v:v.get('published') or 0,reverse=True)
    return dict(items=items,sources=statuses,checked_at=now,refresh_interval=TTL)

def handle(app,actor,body):
    if set(body)!={'action','revision'} or body.get('action')!='external_feed' or type(body.get('revision')) is not str:raise app.Rejected('INVALID_REQUEST')
    if app.identify()!=actor:raise app.Rejected('LOGIN_REQUIRED',401)
    result=aggregate(app.ROOT)
    if app.identify()!=actor:raise app.Rejected('LOGIN_REQUIRED',401)
    return {'external_feed':result}
