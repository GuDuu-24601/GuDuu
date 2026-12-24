# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Version-bound delivery checks and two bounded corrective rounds.

Model findings are explicitly model checks, not human acceptance. Source
documents are read-only inputs and never counted as this task's deliverables.
"""
import hashlib
import json
import re


def outputs(data):
    from .channel_ai_tool_registry import documents
    values=[a for a in documents(data) if not a.get('source_task')]
    parents={a.get('parent') for a in values if a.get('parent')}
    return [a for a in values if a['id'] not in parents]


def context_documents(data):
    from .channel_ai_tool_registry import documents
    docs=documents(data)
    parents={a.get('parent') for a in docs if a.get('parent')}
    return outputs(data)+[a for a in docs if a.get('source_task') and a['id'] not in parents]


def signature(data):
    return hashlib.sha256(json.dumps([data['plan']['goal'], data['plan']['acceptance'],
        [(a['id'],a['sha256']) for a in context_documents(data)], data.get('input_references',[])],
        ensure_ascii=False,sort_keys=True).encode()).hexdigest()


def create(plan):
    parts=[s.strip() for s in re.split(r'[\n；;]+',plan['acceptance']) if s.strip()]
    if len(parts)>24:parts=parts[:23]+['；'.join(parts[23:])]
    return dict(stage='drafting', rounds=0, checks=[dict(id=str(i+1),requirement=s,status='pending',evidence=[],reason='')
        for i,s in enumerate(parts or [plan['acceptance']])], technical=[], budget=None, reason='', approved_signature=None)


def begin(data):
    q=data['quality'];docs=outputs(data)
    technical=[dict(label='Saved documents',passed=bool(docs)),
        dict(label='Stored content hashes',passed=all(hashlib.sha256(a['content'].encode()).hexdigest()==a['sha256'] for a in docs))]
    q['technical']=technical
    if not all(c['passed'] for c in technical):
        q.update(stage='blocked',reason='保存成果缺失或內容校驗失敗，不能標記通過。');return
    current={a['id']:a['sha256'] for a in context_documents(data)}
    for check in q['checks']:
        if check['status']=='passed' and any(current.get(e['id'])!=e['sha256'] for e in check['evidence']):
            check.update(status='pending',reason='相關文件已更新，需要重新檢查。')
    q.update(stage='checking',signature=signature(data),reason='')


def required_child_parent(data):
    """Resolve an explicit child-of-ID acceptance clause against this job's saved documents."""
    acceptance = data.get('plan', {}).get('acceptance', '')
    named = re.findall(
        r'^(?:\s*\d+[.)]\s*)?(?:the (?:revised|updated|new) (?:document|template|version) '
        r'(?:is|must be) saved|save (?:it|the revised (?:document|template))) as a child'
        r'(?: artifact| version| document)? of [^\n.;:]{0,180}?\(`?([a-f0-9]{32})`?\)\.?\s*$',
        acceptance, re.IGNORECASE | re.MULTILINE)
    if not named:
        return None
    from .channel_ai_tool_registry import documents
    docs = documents(data)
    return next((doc for doc in docs if doc['id'] in named
                 and not doc.get('source_task')), None)


def strict_english_word_range(plan):
    bounds = re.search(r'\bstrictly between (\d+) and (\d+) English words\b', plan.get('acceptance',''), re.I)
    if bounds:
        return tuple(map(int, bounds.groups()))
    return None


def english_word_count(body):
    return len(re.findall(r"[A-Za-z]+(?:[-’'][A-Za-z]+)*", body))


def measured_checks(data, checks):
    """Resolve only a standalone template word-count criterion with an unambiguous child."""
    pattern = (r"(?:\d+[.)]\s*)?(?:the )?(?:revised|updated|new) template "
               r"(?:total )?word count (?:is|must be) strictly between (\d+) and (\d+) English words\.?")
    parent = required_child_parent(data)
    if not parent:
        return checks
    children = [doc for doc in outputs(data) if doc.get('parent') == parent['id']]
    if len(children) != 1:
        return checks
    child = children[0]
    body = child['content']
    if not body or hashlib.sha256(body.encode()).hexdigest() != child['sha256']:
        return checks
    result = []
    for check in checks:
        match = re.fullmatch(pattern, check['requirement'].strip(), re.I)
        if match and check['status'] != 'pending':
            count = english_word_count(body)
            low, high = map(int, match.groups())
            check = dict(check, status='passed' if low < count < high else 'failed',
                         reason=f"The saved child template contains {count} English words (required: {low} < count < {high}).",
                         evidence=[dict(id=child['id'], sha256=child['sha256'], quote=body[:160])])
        result.append(check)
    return result


def display(data):
    review = data.get('quality')
    if review and review.get('stage') == 'passed' and review.get('approved_signature') == signature(data):
        return dict(review, checks=measured_checks(data, review['checks']))
    return review


def report(data, raw):
    q=data['quality']
    if q['stage']!='checking' or q['signature']!=signature(data):raise ValueError('review_version_changed')
    result=json.loads(raw)
    pending=[c for c in q['checks'] if c['status']!='passed']
    if type(result)is not list or len(result)!=len(pending):raise ValueError('review_requirements_missing')
    current={a['id']:a for a in context_documents(data)};seen=set();checked=[c for c in q['checks'] if c['status']=='passed']
    for item in result:
        if type(item)is not dict or set(item)!={'id','status','reason','evidence'}:raise ValueError('invalid_review')
        expected=next((c for c in pending if c['id']==item['id']),None)
        if expected is None or item['id'] in seen or item['status'] not in ('passed','failed','unverified'):raise ValueError('invalid_review')
        if type(item['reason'])is not str or not 1<=len(item['reason'])<=1000 or type(item['evidence'])is not list or len(item['evidence'])>16:raise ValueError('invalid_review')
        if item['status']=='passed' and not item['evidence']:raise ValueError('review_evidence_missing')
        for evidence in item['evidence']:
            if type(evidence)is not dict or set(evidence)!={'id','sha256','quote'}:raise ValueError('invalid_review_evidence')
            doc=current.get(evidence['id'])
            if doc is None or doc['sha256']!=evidence['sha256'] or type(evidence['quote'])is not str or not 1<=len(evidence['quote'])<=1500 or evidence['quote'] not in doc['content']:raise ValueError('review_evidence_mismatch')
        seen.add(item['id']);checked.append(dict(expected,**item))
    checked.sort(key=lambda c:int(c['id']))
    checked = measured_checks(data, checked)
    q['checks']=checked
    failures=[c for c in checked if c['status']!='passed']
    if not failures:
        q.update(stage='passed',approved_signature=signature(data),reason='');return
    failed_key=hashlib.sha256(json.dumps([(c['id'],c['reason']) for c in failures],ensure_ascii=False).encode()).hexdigest()
    if q['rounds']>=2 or q.get('last_failure')==failed_key or any(c['status']=='unverified' for c in failures):
        q.update(stage='blocked',reason='檢查仍有未解決項目；已保留成果，不再自動修訂。');return
    q.update(stage='repairing',rounds=q['rounds']+1,last_failure=failed_key,
        repair_ids=list({e['id'] for c in failures for e in c['evidence'] if not current[e['id']].get('source_task')}),
        allow_new=any(not c['evidence'] for c in failures),reason='')


def write_allowed(data, name, args):
    q=data.get('quality')
    if not q:return True
    if q['stage']=='drafting':return True  # Explicit user-requested drafting/revision precedes automatic QA.
    if q['stage']!='repairing':return False
    if name=='guduu.artifacts.write':return q.get('allow_new',False)
    return args.get('id') in q.get('repair_ids',[])


def record_write(data, artifact):
    q=data.get('quality')
    if q and q['stage']=='repairing':
        q['repair_ids']=[artifact['id'] if i==artifact.get('parent') else i for i in q.get('repair_ids',[])]
        q['approved_signature']=None


def prompt(data):
    q=data['quality']
    return dict(stage=q['stage'],rounds=q['rounds'],maximum_rounds=2,checks=[c for c in q['checks'] if c['status']!='passed'],
        cached_passed=[dict(id=c['id'],requirement=c['requirement']) for c in q['checks'] if c['status']=='passed'],
        repair_ids=q.get('repair_ids',[]),budget=q.get('budget'),
        instructions='Return action=finish after drafting or repairing to begin version-bound delivery checks. A premature action=review only starts checking; its report is not accepted. During checking read actual saved files and return action=review with argument a JSON array covering every pending check id exactly once (do not resubmit cached_passed): {id,status:passed|failed|unverified,reason,evidence:[{id:document_id,sha256,quote:exact_excerpt}]}. Compare every corresponding section across all review_documents, including sequence labels, roles, quantities, timing, exercises and required outputs. Explain the concrete comparisons in reason (at most 1000 characters). Keep remaining milestones short (at most 120 characters each); put detailed mismatch findings in reason and notes instead. Conflicting mappings are failed, even if both introductions claim alignment. Quote the actual conflicting body passages from both documents for failed checks so the dependent documents can be repaired. For passed checks cite body evidence for each affected document, not merely its title or self-description. Quotes establish provenance, not truth. Never pass unseen contents. During repairing modify only failed items and their dependent files. Keep correct content unchanged. Return finish to recheck. Do not add style-only revisions or new objectives. Unknown checks must be unverified, not passed.')
