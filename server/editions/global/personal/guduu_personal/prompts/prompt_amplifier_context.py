# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Explicit, bounded personal conversation/file evidence. Never model-selected."""
import hashlib
import re
import json
import attachment_protocol
from guduu_personal.context import history_continuity


def selections(body):
    history, files = body.get('context_turns', []), body.get('context_files', [])
    local = body.get('context_local', [])
    media = body.get('context_media', [])
    if any(type(v) is not list for v in (history,files,local,media)) or len(history)+len(files)+len(local)+len(media)>3:
        return False
    seen = set()
    for kind, entries in (('history',history),('attachment',files),('media',media)):
        for entry in entries:
            if type(entry) is not dict or set(entry) not in ({'id','sha256'},{'id','sha256','thread'}):
                return False
            for key, size in (('id',32),('sha256',64),('thread',32)):
                if key in entry and (type(entry[key]) is not str or not re.fullmatch('[a-f0-9]{'+str(size)+'}',entry[key])):
                    return False
            identity=(kind,entry['id'])
            if identity in seen: return False
            seen.add(identity)
    for entry in local:
        if type(entry) is not dict or set(entry)!={'id','sha256','original_sha256','text','label','extraction'}:
            return False
        for key,size in (('id',32),('sha256',64),('original_sha256',64)):
            if type(entry[key]) is not str or not re.fullmatch('[a-f0-9]{'+str(size)+'}',entry[key]): return False
        if entry['extraction'] not in ('text','pdf','ocr'): return False
        if type(entry['text']) is not str or not entry['text'].strip() or len(entry['text'])>3800: return False
        if type(entry['label']) is not str or not entry['label'].strip() or len(entry['label'])>160: return False
        try:
            if digest(entry['text'])!=entry['sha256']: return False
            entry['label'].encode('utf-8')
        except UnicodeEncodeError: return False
        identity=('local',entry['id'])
        if identity in seen: return False
        seen.add(identity)
    return not seen or body.get('mode')=='visible'


def thread_allowed(app,c,actor,thread,account):
    row=c.execute('SELECT document FROM conversations WHERE actor=? AND id=?',(actor,thread)).fetchone()
    if row is None: raise app.Rejected('CONTEXT_CHANGED',409)
    meta=app.unseal(actor,'thread:'+thread,row['document'])
    if meta.get('bot')!='personal-main' or meta.get('binding')!=app.binding(account):
        raise app.Rejected('CONTEXT_UNAVAILABLE',409)


def turn_text(app,c,actor,thread,identity,account):
    row=c.execute('SELECT document FROM turns WHERE actor=? AND thread=? AND id=? AND status=?',
                  (actor,thread,identity,'succeeded')).fetchone()
    if row is None: raise app.Rejected('CONTEXT_CHANGED',409)
    doc=app.unseal(actor,identity,row['document'])
    if (not history_continuity.recallable(doc) or any(doc.get(k,0)!=account.get(k,0) for k in ('memory_revision','rules_revision','skills_revision')) or
            doc.get('natural_epoch')!=account.get('natural_memory',{}).get('epoch')):
        raise app.Rejected('CONTEXT_CHANGED',409)
    text=doc.get('text')
    if not isinstance(text,str) or not text.strip() or len(text)>2000 or text.lstrip().startswith('/') or doc.get('attachments'):
        raise app.Rejected('CONTEXT_UNAVAILABLE',409)
    try: text.encode("utf-8")
    except UnicodeEncodeError: raise app.Rejected("CONTEXT_UNAVAILABLE",409) from None
    return text


def file_document(app,c,actor,thread,identity,account):
    if not c.execute("SELECT 1 FROM sqlite_master WHERE name='attachments'").fetchone():
        raise app.Rejected('CONTEXT_CHANGED',409)
    row=c.execute('SELECT turn_id,document FROM attachments WHERE actor=? AND thread=? AND id=?',
                  (actor,thread,identity)).fetchone()
    if row is None: raise app.Rejected('CONTEXT_CHANGED',409)
    if row['turn_id']:
        # Only succeeded, revision-compatible original turns; no private room files.
        parent=c.execute('SELECT status,document FROM turns WHERE actor=? AND thread=? AND id=?',
                         (actor,thread,row['turn_id'])).fetchone()
        if parent is None or parent['status']!='succeeded': raise app.Rejected('CONTEXT_CHANGED',409)
        doc=app.unseal(actor,row['turn_id'],parent['document'])
        if any(doc.get(k,0)!=account.get(k,0) for k in ('memory_revision','rules_revision','skills_revision')) or doc.get('natural_epoch')!=account.get('natural_memory',{}).get('epoch'):
            raise app.Rejected('CONTEXT_CHANGED',409)
    elif thread!=account.get('thread'):
        raise app.Rejected('CONTEXT_UNAVAILABLE',409)
    return app.unseal(actor,'attachment:'+identity,row['document'])


def file_text(app,c,actor,thread,identity,account):
    doc=file_document(app,c,actor,thread,identity,account)
    text=doc.get('text')
    if doc.get('kind')=='pdf':
        pages=doc.get('pages')
        if type(pages) is not list or len(pages)>40 or any(type(p) is not dict or type(p.get('text')) is not str or type(p.get('page')) is not int for p in pages):
            raise app.Rejected('CONTEXT_UNAVAILABLE',409)
        text='\n\n'.join('Page '+str(p['page'])+':\n'+p['text'] for p in pages if p['text'].strip())
    if doc.get('kind') not in ('text','pdf') or not isinstance(text,str) or not text.strip() or len(text)>4000:
        raise app.Rejected('CONTEXT_UNAVAILABLE',409)
    try: text.encode('utf-8')
    except UnicodeEncodeError: raise app.Rejected('CONTEXT_UNAVAILABLE',409) from None
    return text,str(doc.get('name',''))[:160]


def media_source(app,c,actor,thread,identity,account):
    doc=file_document(app,c,actor,thread,identity,account)
    kind=doc.get('kind')
    if kind not in ('image','video'): raise app.Rejected('CONTEXT_UNAVAILABLE',409)
    url=doc.get(kind)
    try:
        attachment_protocol.clean_content([{'type':'text','text':'source'},
            {'type':'image_url','image_url':{'url':url,'detail':'low'}}],images_allowed=True)
        if not url.startswith('data:'+kind+'/'): raise ValueError()
        manifest=json.dumps(dict(kind=kind,sha256=digest(url),
            **{key:doc[key] for key in ('width','height','duration_seconds','has_audio') if key in doc}),sort_keys=True)
        if len(manifest)>1000: raise ValueError()
    except (ValueError,TypeError,KeyError): raise app.Rejected('CONTEXT_UNAVAILABLE',409) from None
    return manifest,str(doc.get('name',''))[:160],url,kind


def resolve_media(app,c,actor,body,account):
    media=[]
    for entry in body.get('context_media',[]):
        thread=entry.get('thread',body['thread'])
        thread_allowed(app,c,actor,thread,account)
        text,label,url,kind=media_source(app,c,actor,thread,entry['id'],account)
        if digest(text)!=entry['sha256']: raise app.Rejected('CONTEXT_CHANGED',409)
        media.append((kind,'media:'+entry['id'],url))
    if sum(kind=='video' for kind,_,_ in media)>1: raise app.Rejected('CONTEXT_UNAVAILABLE',409)
    return media


def digest(text):
    return hashlib.sha256(text.encode('utf-8')).hexdigest()


def resolve_sources(app,c,actor,body,account):
    result=[]
    for kind,entries in (('history',body.get('context_turns',[])),('attachment',body.get('context_files',[]))):
        for entry in entries:
            thread=entry.get('thread',body['thread'])
            if thread!=body['thread'] or kind=='attachment': thread_allowed(app,c,actor,thread,account)
            text=turn_text(app,c,actor,thread,entry['id'],account) if kind=='history' else file_text(app,c,actor,thread,entry['id'],account)[0]
            try: actual=digest(text)
            except UnicodeEncodeError: raise app.Rejected('CONTEXT_UNAVAILABLE',409) from None
            if actual!=entry['sha256']: raise app.Rejected('CONTEXT_CHANGED',409)
            result.append((kind+':'+entry['id'],text))
    # Client-provided extraction is user input, not server-verified file contents.
    # Original bytes stay on device; their digest binds client review invalidation.
    for entry in body.get('context_local',[]):
        result.append(('local:'+entry['id'],
            'Client-extracted '+entry['extraction']+' text; original file not verified by server. OCR may contain errors.\n'+entry['text']))
    for entry in body.get('context_media',[]):
        thread=entry.get('thread',body['thread'])
        text,_,_,_=media_source(app,c,actor,thread,entry['id'],account)
        result.append(('media:'+entry['id'],text))
    resolve_media(app,c,actor,body,account)
    return tuple(result)


def discover(app,c,actor,account,include_media=False):
    """Bounded read-only picker. Private account tables only; no external fetch."""
    items=[]
    threads=c.execute('SELECT id FROM conversations WHERE actor=? ORDER BY CASE WHEN id=? THEN 0 ELSE 1 END,updated DESC,id LIMIT 10',(actor,account.get('thread'))).fetchall()
    for row in threads:
        thread=row['id']
        try: thread_allowed(app,c,actor,thread,account)
        except app.Rejected: continue
        turns=c.execute('SELECT id FROM turns WHERE actor=? AND thread=? AND status=? ORDER BY created DESC,id LIMIT 3',
                        (actor,thread,'succeeded')).fetchall()
        for turn in turns:
            try: text=turn_text(app,c,actor,thread,turn['id'],account)
            except app.Rejected: continue
            items.append(dict(kind='history',id=turn['id'],thread=thread,text=text,sha256=digest(text),label=''))
        if c.execute("SELECT 1 FROM sqlite_master WHERE name='attachments'").fetchone():
            files=c.execute('SELECT id FROM attachments WHERE actor=? AND thread=? ORDER BY created DESC,id LIMIT ?',(actor,thread,9 if thread==account.get('thread') else 3)).fetchall()
            for file in files:
                try: text,label=file_text(app,c,actor,thread,file['id'],account)
                except app.Rejected:
                    if include_media:
                        try:
                            text,label,_,kind=media_source(app,c,actor,thread,file['id'],account)
                            items.append(dict(kind='media',media_kind=kind,id=file['id'],thread=thread,text=text,sha256=digest(text),label=label))
                        except app.Rejected: pass
                    continue
                items.append(dict(kind='attachment',id=file['id'],thread=thread,text=text,sha256=digest(text),label=label))
        if len(items)>=12: break
    return items[:12]
