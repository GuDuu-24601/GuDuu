# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Service-specific reads behind a common task delivery contract."""
import json
import re
from guduu_personal.connectors import connector_tools, connector_registry

SERVICES=connector_tools.SERVICES


def state(account, service):
    value=connector_tools.module(service).projection(account)
    return connector_registry.SERVICES[service].projection(value)


def binding(account, service):
    return connector_tools.module(service).binding(account)


def mail_scope(text):
    words = ['one','two','three','four','five','six','seven','eight','nine','ten']
    number = r'(\d{1,3}|one|two|three|four|five|six|seven|eight|nine|ten)'
    recent = r'(?:newest|latest|recent)'
    mail = r'(?:unread\s+)?(?:gmail\s+)?(?:messages|emails|e-mails|mail)\b'
    match = re.search(r'\b'+number+r'\s+'+recent+r'\s+'+mail, text, re.I)
    if match is None:
        match = re.search(r'\b'+recent+r'\s+'+number+r'\s+'+mail, text, re.I)
    if match is None:
        match = re.search(r'(?:最新|最近)\s*([0-9]{1,3}|[一二三四五六七八九十])\s*封(?:未讀|未\u8bfb)?(?:郵件|\u90ae件)', text)
    if match:
        value = match[1].lower()
        limit = int(value) if value.isdigit() else (words.index(value)+1 if value in words else '一二三四五六七八九十'.index(value)+1)
        unread = bool(re.search(r'\bunread\b|未讀|未\u8bfb', text, re.I))
        return dict(limit=max(1,min(limit,50)), query='in:inbox is:unread' if unread else 'in:inbox')
    return dict(limit=50, query='in:inbox is:unread')


def read(app, actor, service, *, request=None):
    if service=='gmail':
        return connector_tools.module(service).gmail_read(app,actor,**mail_scope(request or ''))
    return connector_tools.read(app,actor,service,{}, {})


def clean(result, service):
    if service=='gmail' and result.get('status')=='ready':
        result={'status':'ready','items':[{k:str(v[k])[:300] for k in ('id','from','subject','date','snippet') if k in v}
                 for v in result.get('items',[])[:50]],'partial':bool(result.get('partial')),'checked_at':result.get('checked_at')}
    # Adapters already filter provider credentials and cursors. Fail closed on an
    # oversized snapshot instead of silently claiming a complete analysis.
    if len(json.dumps(result,ensure_ascii=False))>28000:raise ValueError('RESULT_LIMIT')
    return {**result,'connector':service}
