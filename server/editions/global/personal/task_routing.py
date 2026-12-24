# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Bounded task signals and operator-owned routing. No model calls or prompt logs."""
from contextvars import ContextVar
from contextlib import contextmanager
import hashlib
import json
import re

from judgment_schema import TASK_TYPES

# A request-local, validated model recommendation. Never alters policy eligibility.
_judgment = ContextVar('personal_conversation_judgment', default=None)
JUDGED_PURPOSES = frozenset(('dialogue', 'channel-mention', 'channel-auto'))

def use_judgment(value):
    from judgment_schema import valid
    if value is not None and not valid(value):raise ValueError('Invalid judgment')
    return _judgment.set(value)

def reset_judgment(token):
    _judgment.reset(token)

@contextmanager
def judgment_scope(value):
    token=use_judgment(value)
    try:yield
    finally:reset_judgment(token)

def classify_task(text='', *, purpose='', has_images=False, has_video=False):
    if type(text) is not str or len(text) > 120000 or type(has_images) is not bool or type(has_video) is not bool:
        raise ValueError('Invalid task signals')
    if has_video:
        return 'video'
    if has_images:
        return 'vision'
    if purpose in JUDGED_PURPOSES and _judgment.get() is not None:
        return _judgment.get()['task_type']
    if purpose in ('memory', 'memory_import', 'task-memory', 'skill_selection', 'prompt_suggestion'):
        return 'general'
    if len(text) > 12000:
        return 'long_context'
    if purpose == 'github_selection' or re.search(r'代\u7801|代碼|\u7f16程|編程|\u8c03\u8bd5|調試|程序|程式|```|\b(debug|python|typescript|javascript|sql|code|coding|refactor)\b', text, re.I):
        return 'coding'
    if re.search(r'推\u5bfc|推導|\u8bc1明|證明|架\u6784|架構|分析|比\u8f83|比較|\b(reason|prove|architecture|compare|analy[sz]e)\b', text, re.I):
        return 'reasoning'
    if re.search(r'\u5199作|寫作|文案|\u6da6色|潤色|翻\u8bd1|翻譯|\u90ae件|郵件|文章|\b(write|rewrite|translate|draft|email)\b', text, re.I):
        return 'writing'
    return 'reasoning' if len(text) > 1200 else 'general'

def policy_version(config):
    policy = {key: config.get(key) for key in ('model_id', 'general_model_id', 'difficulty_routing', 'routing', 'task_routing', 'endpoints', 'personal_vertex_models')}
    return hashlib.sha256(json.dumps(policy, sort_keys=True, separators=(',', ':')).encode()).hexdigest()

def select_model(config, rows, *, mode, model_id, complexity, task_type=None, allowed_pools=None, difficulty='standard', eligible_ids=None):
    if mode not in ('auto', 'manual') or complexity not in ('standard', 'complex'):
        raise ValueError('Invalid selection')
    if task_type is not None and (type(task_type) is not str or task_type not in TASK_TYPES):
        raise ValueError('Invalid task type')
    task_type = task_type or ('reasoning' if complexity == 'complex' else 'general')
    from model_policy import pool
    if allowed_pools is not None and (type(allowed_pools) is not list or any(p not in ('general','opus','fable') for p in allowed_pools)):
        raise ValueError('Invalid model pools')
    if difficulty not in ('standard','complex','expert') or eligible_ids is not None and (type(eligible_ids) is not list or any(type(v) is not str for v in eligible_ids)):
        raise ValueError('Invalid routing constraints')
    routes = config.get('task_routing', {})
    tiers=config.get('difficulty_routing',{})
    if type(tiers) is not dict or set(tiers)-{'standard','complex','expert'}:raise ValueError('Invalid difficulty routes')
    if type(routes) is not dict or set(routes) - TASK_TYPES:
        raise ValueError('Invalid routing policy')
    if mode == 'manual':
        target, reason = model_id, 'manual'
    elif difficulty in tiers and task_type not in ('vision','video'):
        target, reason = tiers[difficulty], 'task_difficulty'
    elif task_type in routes:
        target, reason = routes[task_type], 'task_policy'
    else:
        target = config.get('routing', {}).get(complexity, config['model_id'])
        reason = 'legacy_policy'
    if type(target) is not str:
        raise ValueError('Invalid routing target')
    row = next((row for row in rows if row['id'] == target), None)
    def permitted(r):
        from attachment_protocol import video_model
        if task_type=='video' and not video_model(r['model']):return False
        return (eligible_ids is None or r['id'] in eligible_ids) and (mode=='manual' or allowed_pools is None or pool(r['model']) in allowed_pools)
    if mode=='auto' and ((row is not None and not permitted(row)) or (task_type=='video' and row is None)):
        candidates=[tiers.get('complex'),tiers.get('standard'),config.get('general_model_id',config['model_id'])]
        row=next((r for candidate in candidates for r in rows if r['id']==candidate and permitted(r)),None)
        if row is None and (eligible_ids is not None or task_type=='video'):
            row=next((r for r in sorted(rows,key=lambda r:r['id']) if permitted(r)),None)
        reason='privacy_budget_policy'
    if row is not None and not permitted(row):raise LookupError('Model not eligible')
    if row is None:
        raise LookupError('Configured model unavailable')
    if task_type == 'vision':
        from attachment_protocol import vision_model
        if not vision_model(row['model']):
            raise LookupError('Selected model does not support images')
    return row, {'task_type': task_type, 'difficulty':difficulty, 'reason': reason, 'policy_version': policy_version(config)}


def assess_difficulty(text, *, purpose='', context_tokens=0):
    """Use validated semantic advice where available; legacy lanes keep their policy.

    This function performs no model call. Privacy/budget filters still win in
    select_model regardless of how the task recommendation was produced.
    """
    if purpose in JUDGED_PURPOSES and _judgment.get() is not None:
        return _judgment.get()['difficulty']
    if purpose in ('memory','memory_import','prompt_suggestion','skill_selection'):
        return 'standard'
    deep=bool(re.search(r'\u4e25格\u8bc1明|嚴格證明|形式化\u9a8c\u8bc1|形式化驗證|多\u9636段|多階段|跨系\u7edf|跨系統|分布式|分散式|深入分析|深入推[\u5bfc導]|[\u590d複][\u6742雜]架[\u6784構]|formal proof|distributed|multi.stage|deep analysis',text,re.I))
    multiple=bool(re.search(r'同\u65f6|同時|分\u522b|分別|逐步|\u5e76且|並且|trade.off|step.by.step|constraints',text,re.I))
    if (deep and multiple) or context_tokens>48000:return 'expert'
    if deep or multiple or context_tokens>16000 or len(text)>1200:return 'complex'
    return 'standard'


def judged():
    """Whether this request carries a validated judgment rather than a text heuristic."""
    return _judgment.get() is not None


def search_requested():
    return (_judgment.get() or {}).get('web_search') is True
