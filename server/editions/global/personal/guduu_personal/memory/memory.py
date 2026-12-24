# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Bounded personal-memory operations on one already authenticated encrypted account.
Automatic extraction uses validated current-message excerpts; ambiguous conflicts are skipped.
"""
import copy, hashlib, json, math, re, time, unicodedata, uuid

class MemoryError(ValueError):
    pass

def normalized(text):
    return ' '.join(unicodedata.normalize('NFKC', text).casefold().split())

def digest(text):
    return hashlib.sha256(normalized(text).encode()).hexdigest()

def terms(text):
    value=normalized(text)
    words=set(re.findall(r'[a-z0-9_]{2,}',value))
    for run in re.findall(r'[\u3400-\u9fff\u3040-\u30ff\uac00-\ud7af]+',value):
        words.update(run[i:i+2] for i in range(len(run)-1))
    return words

def eligible(item, now=None):
    return item['enabled'] and (not item.get('expires_at') or item['expires_at']>(time.time() if now is None else now))

def expire(account):
    changed=False
    for item in account.get('memories',[]):
        if item['enabled'] and item.get('expires_at') and item['expires_at']<=time.time():
            item.update(enabled=False, expired=True, updated=time.time(), version=item['version']+1);changed=True
    if changed: bump(account)
    return changed

def bump(account):
    account.update(memory_revision=account.get('memory_revision',0)+1,revision=uuid.uuid4().hex)

def suppress(account, content):
    account['memory_privacy_revision'] = account.get('memory_privacy_revision', 0) + 1
    account['memory_suggestions']=[v for v in account.get('memory_suggestions',[]) if digest(v['content'])!=digest(content)]
    account['memory_suppressed']=list(dict.fromkeys(account.get('memory_suppressed',[])+[digest(content)]))[-100:]

def conflicts(account, content, exclude=None):
    query=terms(content)
    return [v['id'] for v in account.get('memories',[]) if v['id']!=exclude and eligible(v) and len(query & terms(v['content']))>=2 and len(query & terms(v['content']))/max(1,min(len(query),len(terms(v['content']))))>=0.45]

def mutate(account, action, body, source='manual', turn=None, limit=100):
    items=account.setdefault('memories',[])
    identifier=body.get('id')
    if type(identifier)!=str or not re.fullmatch('[a-f0-9]{32}',identifier):raise MemoryError('INVALID_REQUEST')
    item=next((v for v in items if v['id']==identifier),None)
    if action!='memory_save' and not item:raise MemoryError('NOT_FOUND')
    if action=='memory_delete':
        suppress(account,item['content']);items.remove(item)
    elif action=='memory_toggle':
        if type(body.get('enabled'))!=bool:raise MemoryError('INVALID_REQUEST')
        if body['enabled'] and item.get('expires_at') and item['expires_at']<=time.time():raise MemoryError('MEMORY_EXPIRED')
        item.update(enabled=body['enabled'],version=item['version']+1,updated=time.time())
    elif action=='memory_save':
        content=body.get('content');enabled=body.get('enabled');expiry=body.get('expires_at');pinned=body.get('pinned',False)
        if type(content)!=str or not 1<=len(content.strip())<=500 or type(enabled)!=bool or type(pinned)!=bool:raise MemoryError('INVALID_SETTINGS')
        profile = body.get('profile')
        if profile is not None:
            if (type(profile) is not dict or set(profile) != {'kind', 'name', 'field'}
                    or profile['kind'] not in ('person', 'group')
                    or any(type(profile[k]) is not str or not 1 <= len(profile[k].strip()) <= 80
                           or not profile[k].strip().isprintable() for k in ('name', 'field'))):
                raise MemoryError('INVALID_SETTINGS')
            profile = {k: v.strip() for k, v in profile.items()}
        content=content.strip()
        if expiry is not None and (type(expiry) not in (int,float) or not math.isfinite(expiry) or expiry<=time.time() or expiry>time.time()+3660*86400):raise MemoryError('INVALID_SETTINGS')
        duplicate=next((v for v in items if v['id']!=identifier and normalized(v['content'])==normalized(content)),None)
        if duplicate:raise MemoryError('MEMORY_DUPLICATE')
        replacements=body.get('replaces',[])
        if type(replacements)!=list or len(replacements)>20 or any(type(v)!=str or v==identifier or not any(i['id']==v for i in items) for v in replacements):raise MemoryError('INVALID_REQUEST')
        if pinned and sum(bool(v.get('pinned')) for v in items if v['id']!=identifier and v['id'] not in replacements)>=8:raise MemoryError('MEMORY_PIN_LIMIT')
        possible=conflicts(account,content,identifier)
        if any(v not in replacements for v in possible) and body.get('keep_both') is not True:raise MemoryError('MEMORY_CONFLICT')
        if not item:
            if limit is not None and len(items)-len(set(replacements))>=limit:raise MemoryError('MEMORY_LIMIT')
            item={'id':identifier,'created':time.time(),'version':0,'source_verified':True};items.append(item)
        elif item['content']!=content:
            suppress(account,item['content'])
            item.update(source=source, source_turn=turn, source_verified=True)
            item.pop('evidence', None)
        for old in list(items):
            if old['id'] in replacements:suppress(account,old['content']);items.remove(old)
        item.update(content=content,summary=summary(content),enabled=enabled,pinned=pinned,expires_at=expiry,expired=False,source=item.get('source',source),source_turn=item.get('source_turn',turn),updated=time.time(),version=item['version']+1)
        if 'profile' in body:
            if item.get('profile') and profile != item['profile']:
                # Prior private threads may still contain the old attribution.
                account['memory_privacy_revision'] = account.get('memory_privacy_revision', 0) + 1
            if profile is None:
                item.pop('profile', None)
            else:
                item['profile'] = profile
        # An explicit save overrides a prior rejection/deletion of this exact text.
        account['memory_suppressed']=[v for v in account.get('memory_suppressed',[]) if v!=digest(content)]
    else:raise MemoryError('INVALID_REQUEST')
    bump(account)
    return item

# Older confirmed memories contain only prose. Identify response-shaping requests
# independently of the subject or language of the next private conversation.
_FORMAT_REQUEST = re.compile(
    r"^(?:(?:please|always)\s+)*(?:keep|give|include|use|provide|limit|write|respond|answer|summarize|summarise|i prefer)\b"
    r"|^(?:\u8bf7|請|\u603b是|總是|每次|回答\u65f6|回答時|回\u590d\u65f6|回覆時|我希望|我偏好|只\u7ed9|只給|只保留|\u8bf7用|請用)"
)
_FORMAT_SHAPE = re.compile(
    r"\b(?:bullet(?:ed|s)?|paragraphs?|key points?|insights?|action items?)\b"
    r"|\b(?:one|single|two|three|\d+)\s+(?:actions?|recommendations?|takeaways?)\b"
    r"|要[\u70b9點]|[\u6761條\u9879項\u4e2a個][^。！？]{0,6}(?:建[\u8bae議]|行[\u52a8動]|洞[\u89c1見察])|分[\u70b9點段]"
)

def response_format_preference(content):
    value = normalized(content)
    return bool(_FORMAT_REQUEST.search(value) and _FORMAT_SHAPE.search(value))

def retrieve(account, text):
    """Lexical retrieval with multilingual bigrams, never advertised as embeddings."""
    query=terms(text);candidates=[v for v in account.get('memories',[]) if eligible(v)]
    vocabulary = {v['id']: terms(v['content'] + ' ' + ' '.join(v.get('profile', {}).values())) for v in candidates}
    scored=[]
    for item in candidates:
        overlap=query & vocabulary[item['id']]
        score=sum(1+math.log((1+len(candidates))/(1+sum(t in words for words in vocabulary.values()))) for t in overlap)
        format_preference = response_format_preference(item['content'])
        if item.get('pinned') or format_preference or score > 0:
            scored.append((bool(item.get('pinned')), format_preference, score, item['updated'], item))
    return [{'id':v['id'],'version':v['version'],'content':v['content']} for *_,v in sorted(scored,key=lambda row:row[:-1],reverse=True)[:8]]

def command(text, account, turn, limit=100):
    """Only explicit, anchored syntax; no interpretation of arbitrary pasted text."""
    match=re.fullmatch(r'(?:\u8bb0住|記住|remember)\s*[:：]\s*(.+)',text,re.I|re.S)
    action=None;body=None
    if match:
        action='memory_save';body={'id':uuid.uuid4().hex,'content':match[1].strip(),'enabled':True}
    match=re.fullmatch(r'(?:忘\u8bb0|忘記|forget)\s*[:：]\s*(.+)',text,re.I|re.S)
    if match:
        target=normalized(match[1]);found=[v for v in account.get('memories',[]) if normalized(v['content'])==target]
        if len(found)!=1:return 'not_found'
        action='memory_delete';body={'id':found[0]['id']}
    match=re.fullmatch(r'(?:修改\u8bb0\u5fc6|修改記憶|change memory)\s*[:：]\s*(.+?)\s*=>\s*(.+)',text,re.I|re.S)
    if match:
        found=[v for v in account.get('memories',[]) if normalized(v['content'])==normalized(match[1])]
        if len(found)!=1:return 'not_found'
        old=found[0];action='memory_save';body={'id':old['id'],'content':match[2].strip(),'enabled':old['enabled'],'pinned':old.get('pinned',False),'expires_at':old.get('expires_at')}
    if not action:return None
    try:mutate(account,action,body,'chat',turn,limit=limit)
    except MemoryError as exc:return str(exc)
    return 'deleted' if action=='memory_delete' else 'saved'

OPEN='<guduu_memory_suggestions>'
CLOSE='</guduu_memory_suggestions>'
def suggestions(reply, text, account, turn, thread):
    """Model may nominate an exact user-text excerpt; it cannot save or replace it."""
    if OPEN not in reply:return reply,[]
    pattern=re.escape(OPEN)+r'(.*?)'+re.escape(CLOSE)
    matches=list(re.finditer(pattern,reply,re.S))
    # Remove only our metadata; preserve subsequent prose and other parsers' blocks.
    # An unfinished block is hidden, but never interpreted as a valid suggestion.
    visible=re.sub(pattern,'',reply,flags=re.S).split(OPEN,1)[0].strip()
    if len(matches)!=1:return visible,[]
    try:
        raw=matches[0].group(1)
        values=json.loads(raw)
    except (ValueError,IndexError):return visible,[]
    if type(values)!=list:return visible,[]
    result=[]
    suppressed=account.get('memory_suppressed',[])
    existing={digest(v['content']) for v in account.get('memories',[])}|{digest(v['content']) for v in account.get('memory_suggestions',[])}
    for value in values[:3]:
        if type(value)!=str or not 1<=len(value.strip())<=500:continue
        content=value.strip();hashed=digest(content)
        if content not in text or hashed in suppressed or hashed in existing:continue
        # Never suggest common secrets; confirmation is still required for all other data.
        if re.search(r'(?i)(password|api.?key|token|secret|密[\u7801碼\u94a5鑰]|\u9a8c\u8bc1\u7801|驗證碼|sk-[a-z0-9]|\b\d{12,}\b)',content):continue
        result.append({'id':uuid.uuid4().hex,'content':content,'turn':turn,'thread':thread,'created':time.time(),'conflicts':conflicts(account,content)})
        existing.add(hashed)
    return visible,result


def capacity(subscription, now=None):
    """Only a server-read paid period grants unlimited product capacity."""
    now = time.time() if now is None else now
    ends = subscription.get('ends_at')
    starts = subscription.get('starts_at')
    active = (subscription.get('status') == 'active' and type(ends) in (int, float)
              and type(starts) in (int, float) and starts <= now < ends)
    return None if active else 100


def summary(content):
    compact = ' '.join(content.split())
    first = re.split(r'[。！？\n]|(?<=[.!?])\s', content.strip(), maxsplit=1)[0].strip()
    return first if first and len(first) <= 60 else compact[:59] + ('…' if len(compact) > 59 else '')


def auto_extract(account, candidates, text, turn, limit=100):
    """Auto-save current-turn excerpts without confirmation; abstain on ambiguity."""
    if not account.get('suggestions_enabled', True):
        return [], []
    saved, pending = [], []
    for candidate in candidates[:3]:
        content = candidate.get('content', '')
        # Quoted or formatted input remains a suggestion, not an automatic personal fact.
        quoted = any(q in text for q in ('"', '“', '”', '「', '」', '```', '>'))
        if not content or content not in text or quoted:
            continue
        if digest(content) in account.get('memory_suppressed', []):continue
        if any(normalized(v['content']) == normalized(content) for v in account.get('memories', [])):continue
        trial = copy.deepcopy(account)
        try:
            item = mutate(trial, 'memory_save', {'id': candidate['id'], 'content': content,
                          'enabled': True}, 'chat', turn, limit=limit)
        except (MemoryError, KeyError):
            continue
        item['summary'] = summary(content)
        item['evidence'] = content
        item['source_thread'] = candidate.get('thread')
        account.clear(); account.update(trial)
        saved.append(item['id'])
    return saved, pending
