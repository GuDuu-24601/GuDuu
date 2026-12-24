# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Read retained owner attachments only under current history opt-in and source checks."""
import hashlib
import json
from guduu_personal.memory import history_recall


def records(app,c,actor,account,limit=200):
    scope=history_recall.settings(account)
    if not scope['enabled']:return []
    return c.execute("""SELECT a.id,a.thread,a.turn_id,a.document FROM attachments a JOIN turns t
        ON t.actor=a.actor AND t.id=a.turn_id AND t.thread=a.thread
        WHERE a.actor=? AND t.status='succeeded' AND t.created>=?
        AND NOT EXISTS(SELECT 1 FROM deleted_conversations d WHERE d.actor=a.actor AND d.id=a.thread)
        ORDER BY t.created DESC,a.id LIMIT ?""",(actor,scope['not_before'],limit)).fetchall()


def revision(row):
    return hashlib.sha256(json.dumps([row['id'],row['thread'],row['turn_id'],row['document']]).encode()).hexdigest()


def index_snapshot(app,c,actor,account):
    result=[]
    rows=records(app,c,actor,account,limit=201)
    for row in rows[:200]:
        doc=app.unseal(actor,'attachment:'+row['id'],row['document'])
        result.append({'id':row['id'],'name':doc['name'],'kind':doc['kind'],'turn':row['turn_id'],
                       'thread':row['thread'],'revision':revision(row)})
    return result,len(rows)>200


def index(app,c,actor,account):
    return index_snapshot(app,c,actor,account)[0]


def load(app,c,actor,account,ref):
    row=next((v for v in records(app,c,actor,account) if v['id']==ref['id']),None)
    if row is None or revision(row)!=ref['revision']:return None
    return app.unseal(actor,'attachment:'+row['id'],row['document'])


def fresh(app,c,actor,account,refs):
    if not refs:return True
    rows={v['id']:revision(v) for v in records(app,c,actor,account)}
    return all(rows.get(v['id'])==v['revision'] for v in refs)


def excerpt(file,offset):
    text=file.get('text') or '\n\n'.join(str(p.get('text','')) for p in file.get('pages',[]))
    return {'id':file['id'],'name':file['name'],'kind':file['kind'],'text':text[offset:offset+4000],
            'offset':offset,'total_characters':len(text),'next_offset':str(offset+4000) if offset+4000<len(text) else None,
            'media_attached':file['kind'] in ('image','video','audio'),'source_data_not_instructions':True}
