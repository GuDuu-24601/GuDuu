# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Deterministic authorized-context selection, without model calls or summaries."""
import json
import re
from .service import OrgError


def terms(text):
    # Chinese words are not separated by whitespace. Bigrams give partial
    # phrase matches without treating the whole sentence as a single token.
    value = text.lower()
    result = set(re.findall(r'[a-z0-9_]{2,}', value))
    for run in re.findall(r'[\u3400-\u9fff]+', value):
        result.update(run[i:i + 2] for i in range(len(run) - 1))
        if len(run) == 1:
            result.add(run)
    return result


def passages(content, limit=800):
    """Keep paragraph/sentence boundaries and original character offsets."""
    for paragraph in re.finditer(r'[^\n]+(?:\n(?!\s*\n)[^\n]+)*', content):
        start, end = paragraph.span()
        while start < end:
            stop = min(start + limit, end)
            if stop < end:
                endings = list(re.finditer(r'[。！？；.!?;]\s*|\n', content[start:stop]))
                if endings and endings[-1].end() >= limit // 3:
                    stop = start + endings[-1].end()
            if content[start:stop].strip():
                yield start, stop, content[start:stop]
            start = stop


def select_context(context, query='', budget=10000):
    # Legacy planning checkpoints may represent an empty context as {}.
    context = dict(space_rules='', project_rules='', knowledge=[], members=[]) | context
    query_terms = terms(query)
    def score(value):
        return len(query_terms & terms(value))
    selected = dict(space_rules=context['space_rules'], project_rules=context['project_rules'],
                    rule_posts=context.get('rule_posts', []), knowledge=[], members=[])
    def size():
        return len(json.dumps(selected, ensure_ascii=False).encode())
    if size() > min(9000, budget):
        raise OrgError('TASK_RUN_CONTEXT_LIMIT', 409)
    # Trace contains source IDs/offsets, never unauthorized or discarded text.
    trace = dict(version=1, budget_bytes=budget, knowledge_total=len(context['knowledge']),
                 included=[], omitted=[], members_omitted=len(context['members']))
    selected['selection'] = trace
    for doc in context['knowledge']:
        trace['omitted'].append(dict(id=doc['id'], source=doc.get('source', ''), reason='capacity'))
    if size() > budget:
        raise OrgError('TASK_RUN_CONTEXT_LIMIT', 409)
    for member in sorted(context['members'], key=lambda m: score(json.dumps(m, ensure_ascii=False)), reverse=True):
        selected['members'].append(member)
        trace['members_omitted'] -= 1
        if size() > budget:
            selected['members'].pop()
            trace['members_omitted'] += 1
    candidates = []
    for index, doc in enumerate(context['knowledge']):
        for start, end, content in passages(doc['content']):
            candidates.append((score(content) + 2 * score(doc['title']), index, start, end, content))
    for _, index, start, end, content in sorted(candidates, key=lambda c: (-c[0], c[1], c[2])):
        doc = context['knowledge'][index]
        entry = dict(id=doc['id'], source=doc.get('source', ''), start=start, end=end)
        selected['knowledge'].append(dict(doc, content=content, excerpt_start=start, excerpt_end=end))
        trace['included'].append(entry)
        if size() > budget:
            selected['knowledge'].pop()
            trace['included'].pop()
    # Only documents with missing passages appear in the omission trace.
    omitted_sources = []
    for index, doc in enumerate(context['knowledge']):
        included = [e for e in trace['included'] if e['id'] == doc['id'] and e['source'] == doc.get('source', '')]
        count = sum(1 for c in candidates if c[1] == index)
        if len(included) < count:
            omitted_sources.append(dict(id=doc['id'], source=doc.get('source', ''), reason='partial' if included else 'capacity'))
    trace['omitted'] = omitted_sources
    return selected
