# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Bounded public topic retrieval; never sends conversation evidence or identity."""
import concurrent.futures
import hashlib
import json
import time
import urllib.parse
from contextlib import contextmanager
import fcntl
import sqlite3
from guduu_personal.discovery import external_feed as feed
from guduu_personal.accounts import personalization

TTL = 3600
PROVIDERS = ('interest-news', 'interest-social')

def topics(account):
    tags = [v for k in ('personal', 'work') for v in personalization.snapshot(account)[k] if v['enabled'] and v['feed']]
    learned = {v.get('tag_id'): v for v in account.get('feed_interest_discovery', {}).get('learned', []) if any(t['id']==v.get('tag_id') and t['name']==v.get('name') for t in tags)}
    result = []
    for tag in tags:
        for query in learned.get(tag['id'], {}).get('queries', [tag['name']]):
            query = ' '.join(''.join(c if c.isalnum() or c in ' -' else ' ' for c in query).split())[:60]
            if len(query) >= 2 and query not in result: result.append(query)
    # Rotate across all interests hourly, keeping provider load bounded.
    if result:
        offset = (int(time.time()) // TTL * 3) % len(result)
        result = result[offset:] + result[:offset]
    return result[:3]

def request_spec(provider, query):
    if provider == 'interest-news':
        locale = ('zh-TW','TW','TW:zh-Hant') if any('\u4e00'<=c<='\u9fff' for c in query) else ('ja','JP','JP:ja') if any('\u3040'<=c<='\u30ff' for c in query) else ('ko','KR','KR:ko') if any('\uac00'<=c<='\ud7af' for c in query) else ('en-US','US','US:en')
        return 'https://news.google.com/rss/search', dict(q='"'+query+'" when:7d',hl=locale[0],gl=locale[1],ceid=locale[2])
    if provider == 'interest-social':
        return 'https://hn.algolia.com/api/v1/search_by_date', dict(query=query, tags='story', hitsPerPage=10)
    raise ValueError('Unknown provider')

def fetch(provider, query):
    from guduu_personal.privacy import privacy_http as httpx
    endpoint, params = request_spec(provider, query)
    raw = bytearray(); start = time.monotonic()
    with httpx.Client(timeout=5, follow_redirects=False, trust_env=False) as client:
        with client.stream('GET', endpoint, params=params, headers={'User-Agent':'GuDuuFeed/1.0'}) as response:
            response.raise_for_status()
            for chunk in response.iter_bytes():
                raw.extend(chunk)
                if len(raw)>feed.MAX_BYTES or time.monotonic()-start>8: raise ValueError('Limit')
    if provider == 'interest-news':
        return parse(provider, bytes(raw))
    return parse(provider, json.loads(raw))

def parse(provider, value):
    if provider == 'interest-news':
        return feed.parse((provider,'興趣新聞 · Google News','news',''),value)
    result=[]
    source=(provider, '興趣社群 · Hacker News', 'social', '')
    for row in value.get('hits', [])[:10]:
        if not isinstance(row,dict):continue
        item=feed.story(source,row.get('title'),'',row.get('url'),feed.stamp(row.get('created_at')),row.get('author',''))
        if item:result.append(item)
    return result

@contextmanager
def database(root):
    c=sqlite3.connect(root/'interest-feed.sqlite3',timeout=2)
    c.row_factory=sqlite3.Row
    c.execute('CREATE TABLE IF NOT EXISTS cache (key TEXT PRIMARY KEY, value TEXT NOT NULL, expires REAL NOT NULL)')
    try:
        with c:yield c
    finally:c.close()

def aggregate(root, actor, queries, providers=PROVIDERS, fetcher=fetch, now=None):
    now=time.time() if now is None else now
    key=hashlib.sha256(json.dumps([actor,queries,sorted(providers)],ensure_ascii=False).encode()).hexdigest()
    def read():
        with database(root) as c:
            row=c.execute('SELECT * FROM cache WHERE key=?',(key,)).fetchone()
            return dict(row) if row else None
    cached=read()
    if cached and cached['expires']>now:return json.loads(cached['value'])
    with (root/('interest-feed-'+hashlib.sha256(actor.encode()).hexdigest()+'.lock')).open('a') as lock:
        try:fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError:return dict(items=[],sources=[],status='refreshing')
        cached=read()
        if cached and cached['expires']>now:return json.loads(cached['value'])
        def pull(pair):
            provider,query=pair
            try:return provider,fetcher(provider,query),False
            except Exception:return provider,[],True
        items=[];errors=set();seen=set()
        with concurrent.futures.ThreadPoolExecutor(max_workers=3) as pool:
            for provider,rows,error in pool.map(pull,[(p,q) for p in providers for q in queries]):
                if error:errors.add(provider)
                for item in rows:
                    if item['url'] not in seen:seen.add(item['url']);items.append(item)
        result=dict(items=items,sources=[dict(id=p,name='興趣新聞 · Google News' if p=='interest-news' else '興趣社群 · Hacker News',status='unavailable' if p in errors else 'ready') for p in providers],status='partial' if errors else 'ready',checked_at=now)
        with database(root) as c:
            c.execute('DELETE FROM cache WHERE expires<?',(now,))
            c.execute('INSERT OR REPLACE INTO cache VALUES (?,?,?)',(key,json.dumps(result),now+(120 if errors else TTL)))
        return result

def handle(app,actor,body):
    if set(body)!={'action','revision','sources'} or body['action']!='interest_feed' or type(body['revision']) is not str or type(body['sources']) is not list or len(body['sources'])>2 or not all(type(p) is str and p in PROVIDERS for p in body['sources']):raise app.Rejected('INVALID_REQUEST')
    if app.identify()!=actor:raise app.Rejected('LOGIN_REQUIRED',401)
    with app.database() as c:queries=topics(app.account(c,actor))
    result=aggregate(app.ROOT,actor,queries,tuple(sorted(set(body['sources'])))) if queries else dict(items=[],sources=[],status='empty')
    if app.identify()!=actor:raise app.Rejected('LOGIN_REQUIRED',401)
    # Deleted/disabled topics must not leak through an in-flight request.
    with app.database() as c:current=topics(app.account(c,actor))
    if current!=queries:result=dict(items=[],sources=[],status='changed')
    return {'interest_feed':result}
