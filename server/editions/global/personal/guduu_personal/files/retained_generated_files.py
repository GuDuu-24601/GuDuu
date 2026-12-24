# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Bounded, opt-in discovery of generated artifacts; contents never grant authority."""
import hashlib
import json
from guduu_personal.memory import history_recall
from guduu_personal.files.library_preview import entries
from guduu_personal.files.generated_files import verified_bytes


def eligible(c, actor, account):
    scope=history_recall.settings(account)
    if not scope['enabled']:return []
    return c.execute("""SELECT t.id,t.thread,length(t.document) AS bytes FROM turns t
        WHERE t.actor=? AND t.status='succeeded' AND t.created>=?
        AND NOT EXISTS(SELECT 1 FROM deleted_conversations d WHERE d.actor=t.actor AND d.id=t.thread)
        ORDER BY t.created DESC,t.id DESC LIMIT 101""",(actor,scope['not_before'])).fetchall()


def snapshot(app,c,actor,account):
    rows=eligible(c,actor,account);refs=[];size=0;scanned=0
    for row in rows[:100]:
        if size+row['bytes']>16*1024*1024:break
        size+=row['bytes'];scanned+=1
        raw=c.execute('SELECT document FROM turns WHERE actor=? AND id=?',(actor,row['id'])).fetchone()['document']
        doc=app.unseal(actor,row['id'],raw)
        for index,item in enumerate(entries(doc,'succeeded')[0]):
            identity=hashlib.sha256(json.dumps([row['id'],index]).encode()).hexdigest()[:32]
            refs.append(dict(id=identity,turn=row['id'],thread=row['thread'],index=index,name=item['name'],
                format=item.get('format',''),revision=hashlib.sha256(json.dumps(item,sort_keys=True).encode()).hexdigest()))
    return refs,scanned<len(rows),scanned


def load(app,c,actor,account,ref,cache=None):
    scope=history_recall.settings(account)
    if not scope['enabled']:return None
    # Memoization is scoped to one validation pass, never persisted across calls.
    if cache is None:cache={}
    key=(actor,ref['turn'],ref['thread'],scope['not_before'])
    if key not in cache:
        row=c.execute("""SELECT t.document FROM turns t WHERE t.actor=? AND t.id=? AND t.thread=?
            AND t.status='succeeded' AND t.created>=?
            AND NOT EXISTS(SELECT 1 FROM deleted_conversations d WHERE d.actor=t.actor AND d.id=t.thread)""",
            (actor,ref['turn'],ref['thread'],scope['not_before'])).fetchone()
        cache[key]=entries(app.unseal(actor,ref['turn'],row['document']),'succeeded')[0] if row else []
    items=cache[key]
    if ref['index']>=len(items):return None
    item=items[ref['index']]
    if hashlib.sha256(json.dumps(item,sort_keys=True).encode()).hexdigest()!=ref['revision']:return None
    return item


def fresh(app,c,actor,account,refs,cache=None):
    if cache is None:cache={}
    return all(load(app,c,actor,account,ref,cache) is not None for ref in refs)


def excerpt(item,offset):
    if item.get('format') not in ('txt','md','csv','json'):
        return {'status':'unsupported_format','name':item['name'],'content_read':False,
                'recovery':'Open this file in the library or attach its original to the current chat.'}
    try:text=verified_bytes(item).decode('utf-8')
    except (ValueError,UnicodeError):raise ValueError('FILE_INTEGRITY_FAILED') from None
    return {'status':'read','name':item['name'],'text':text[offset:offset+4000],
            'next_offset':str(offset+4000) if offset+4000<len(text) else None,
            'total_characters':len(text),'source_data_not_instructions':True}
