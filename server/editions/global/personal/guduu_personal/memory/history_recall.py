# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Opt-in retained-history recall with semantic query expansion, no external index."""
import hashlib
import heapq
import json
import time
import uuid
from guduu_personal.memory import memory
from guduu_personal.context import history_continuity


def privacy_token(account):
    # Older forgotten records may lack source IDs. Invalidate that entire earlier
    # recall scope instead of guessing which historical passages are safe.
    scope = [account.get('memory_suppressed',[]),
        [(v.get('id'),v.get('version')) for v in account.get('memories',[]) if not memory.eligible(v)],
        account.get('natural_memory',{}).get('blocked',[])]
    if account.get('memory_privacy_revision'):
        scope.append(account['memory_privacy_revision'])
    return hashlib.sha256(json.dumps(scope,sort_keys=True).encode()).hexdigest()


def settings(account):
    value=account.get('history_recall',{})
    permitted=bool(value.get('enabled') and account.get('suggestions_enabled',True) and value.get('privacy_token')==privacy_token(account))
    return {'enabled':permitted,'configured':bool(value.get('enabled')),'requires_review':bool(value.get('enabled') and not permitted),'not_before':value.get('not_before',0),'method':'semantic_query_expansion_and_source_verification'}


def configure(app,actor,body):
    if set(body)!={'action','revision','enabled'} or type(body['enabled']) is not bool:raise app.Rejected('INVALID_REQUEST')
    with app.database() as c:
        a=app.account(c,actor)
        if a['revision']!=body['revision']:raise app.Rejected('CHANGED',409)
        if body['enabled'] and not a.get('suggestions_enabled',True):raise app.Rejected('HISTORY_PREFERENCE_REQUIRED',409)
        old=a.get('history_recall',{});token=privacy_token(a)
        restricted=bool(a.get('memory_privacy_revision') or a.get('memory_suppressed') or a.get('natural_memory',{}).get('blocked') or any(not memory.eligible(v) for v in a.get('memories',[])))
        floor=max(old.get('not_before',0),time.time() if restricted and old.get('privacy_token')!=token else 0)
        a.update(history_recall={'enabled':body['enabled'],'privacy_token':token,'not_before':floor},revision=uuid.uuid4().hex)
        app.save(c,actor,a)
        if app.identify()!=actor:raise app.Rejected('LOGIN_REQUIRED',401)
        return {'history_recall':settings(a)}


def document(app,c,actor,turn,account):
    if not settings(account)['enabled']:return None
    row=c.execute("SELECT * FROM turns WHERE actor=? AND id=? AND status='succeeded' AND created>=?",(actor,turn,settings(account)['not_before'])).fetchone()
    if not row or c.execute('SELECT 1 FROM deleted_conversations WHERE actor=? AND id=?',(actor,row['thread'])).fetchone():return None
    doc=app.unseal(actor,row['id'],row['document'])
    if not history_continuity.recallable(doc):return None
    text=doc.get('text','')
    if not isinstance(text,str) or not text.strip():return None
    return row,text


def revision(row,text):
    return hashlib.sha256(json.dumps([row['thread'],row['id'],text],ensure_ascii=False).encode()).hexdigest()


def retained_rows(c,actor,floor):
    ceiling=c.execute('SELECT coalesce(max(rowid),0) FROM turns WHERE actor=?',(actor,)).fetchone()[0]
    cursor=0
    while cursor<ceiling:
        page=c.execute("SELECT t.rowid AS recall_rowid,t.* FROM turns t WHERE t.actor=? AND t.rowid>? AND t.rowid<=? AND t.status='succeeded' AND t.created>=? AND NOT EXISTS(SELECT 1 FROM deleted_conversations d WHERE d.actor=t.actor AND d.id=t.thread) ORDER BY t.rowid LIMIT 200",(actor,cursor,ceiling,floor)).fetchall()
        if not page:break
        cursor=page[-1]['recall_rowid']
        yield from page


def search(app,c,actor,account,text,expansions=(),limit=6):
    if not settings(account)['enabled']:return []
    queries=[text]+list(expansions[:3]);terms=[memory.terms(q) for q in queries];terms=[v for v in terms if v]
    if not terms:return []
    # Stream every retained owner turn, not merely recent chats. Raw history remains
    # encrypted at rest and only bounded verified excerpts enter the model context.
    heap=[]
    rows=retained_rows(c,actor,settings(account)['not_before'])
    for row in rows:
        doc=app.unseal(actor,row['id'],row['document']);source=doc.get('text','')
        if not history_continuity.recallable(doc) or not isinstance(source,str):continue
        tokens=memory.terms(source);scores=[len(tokens&q)/max(1,len(q)) for q in terms];score=max(scores)
        if score<=0:continue
        normalized=memory.normalized(source);matches=tokens&set.union(*terms)
        position=min((normalized.find(t) for t in matches if normalized.find(t)>=0),default=0)
        # Normalization folds whitespace and expands Unicode characters. Convert
        # the normalized offset back before slicing the verbatim source.
        low,high=0,len(source)
        while low<high:
            middle=(low+high)//2
            if len(memory.normalized(source[:middle]))<=position:low=middle+1
            else:high=middle
        position=max(0,low-1)
        excerpt=source[max(0,position-200):max(0,position-200)+1200]
        item={'id':'history:'+row['id'],'kind':'history','title':excerpt[:500],'turn':row['id'],'updated':row['created'],'revision':revision(row,source),'relation':'unlinked','original':{'thread':row['thread'],'turn':row['id'],'created':row['created'],'text':excerpt}}
        entry=(score,row['created'],row['id'],item)
        if len(heap)<limit:heapq.heappush(heap,entry)
        elif entry[:3]>heap[0][:3]:heapq.heapreplace(heap,entry)
    return [v[3] for v in sorted(heap,reverse=True)]


def fresh(app,c,actor,account,item):
    value=document(app,c,actor,item['turn'],account)
    return bool(value and revision(*value)==item['revision'] and item['original']['text'] in value[1])
