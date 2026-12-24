# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Read-only personal tools for the agent loop.

Tools receive a plain-data snapshot prepared by the host from the already authenticated
account (`tool_data`). They never open the database, network, files or credentials, and
cannot write anything. Keeping the input as plain data also keeps the task checkpoint key
deterministic, so an uncertain turn is never silently replayed.
"""
import math
import time

from guduu_personal.memory import memory
from guduu_personal.memory import memory_views
from guduu_personal.execution.agent_loop import Tool

SEARCH_LIMIT = 8
SNAPSHOT_LIMIT = 200


def snapshot(account, natural):
    """Current, enabled memories only. Forgotten or disabled entries are never included."""
    rows = memory_views.owner_entries(account, natural=natural)
    extra = {}
    if not natural:
        overview = memory_views.profile_overview(account.get('memories', []))
        extra['memory_review_counts'] = {reason: sum(f['reason'] == reason for f in overview['review']) for reason in ('expired', 'expiring', 'possible_conflict')}
        profiles = {item['id']: item for item in account.get('memories', []) if item.get('profile')}
        for row in rows:
            if row['id'] in profiles:
                record = profiles[row['id']]
                row.update(profile=record['profile'], updated=record.get('updated',record.get('created',0)))
    return {**extra, 'memories': rows[-SNAPSHOT_LIMIT:], 'observed_at':time.time()}


def search(rows, query):
    exact = next((r for r in rows if r['id'] == query and 'origin' in r), None)
    if exact is not None:
        return [{k: exact[k] for k in ('id','content','origin')}]
    words = memory.terms(query)
    if not words:
        return []
    vocabulary = [memory.terms(row['content'] + ' ' + ' '.join(row.get('profile', {}).values())) for row in rows]
    scored = []
    for row, tokens in zip(rows, vocabulary):
        overlap = words & tokens
        if overlap:
            weight = sum(1 + math.log((1 + len(rows)) / (1 + sum(t in tokens for tokens in vocabulary))) for t in overlap)
            scored.append((weight, row))
    scored.sort(key=lambda v: v[0], reverse=True)
    return [{k: r[k] for k in ('id', 'content', 'origin', 'profile') if k in r} for _, r in scored[:SEARCH_LIMIT]]


def build(tool_data, clock=time.time):
    if type(tool_data) is not dict:
        return []
    rows = tool_data.get('memories') if type(tool_data.get('memories')) is list else []
    observed=tool_data.get('observed_at',clock())
    tools = [Tool('current_time', 'UTC date and time captured for this request snapshot. A resumed request retains this timestamp; it is not a fresh clock reading.', {},
                  lambda args: {'utc': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime(observed)),
                                'weekday': time.strftime('%A', time.gmtime(observed))})]
    if rows:
        tools.append(Tool('memory_search',
                          'Search what this user explicitly asked you to remember, with your own keywords in any language. '
                          'Search by person or group name and field when the owner has assigned a profile. Returns matching entries, IDs and available private source references. Explain a source only from its returned origin. Use the exact cited memory ID for a source follow-up. Use when earlier personal context may matter and it is not already supplied.',
                          {'query': {'description': 'keywords to search for', 'required': True, 'max': 200}},
                          lambda args, rows=rows: {'matches': search(rows, args['query'])}))
    snapshot_full = len(rows) == SNAPSHOT_LIMIT
    profiled = [r for r in rows if r.get('profile')]
    if profiled:
        def read_profile(args):
            matches = [r for r in profiled if r['profile']['kind'] == args['kind']
                       and memory.normalized(r['profile']['name']) == memory.normalized(args['name'])]
            matches.sort(key=lambda r: r.get('updated', 0), reverse=True)
            return {'entries': matches[:SEARCH_LIMIT], 'matched_in_snapshot': len(matches),
                    'partial': len(matches) > SEARCH_LIMIT or snapshot_full}
        tools.append(Tool('memory_profile', 'Read owner-confirmed notes for one person or group by exact name, most recently updated first. Cite available origins. Multiple entries for a field need owner review before choosing a value.',
                          {'kind': {'description':'person or group','required':True,'max':6},
                           'name': {'description':'Exact profile name','required':True,'max':80}},
                          read_profile))
    if 'memory_review_counts' in tool_data:
        tools.append(Tool('memory_health', 'Read counts of expired, expiring and potentially conflicting private memories. Ask the owner to review findings in Memory settings before editing.', {},
                          lambda args: tool_data['memory_review_counts']))
    ideas=tool_data.get('ideas',[])
    if ideas:
        def find_ideas(args):
            query=args.get('query','').strip().casefold()
            matches=[v for v in ideas if not query or query in v.get('text','').casefold()]
            return {'items':[{k:v.get(k,'') for k in ('id','revision','stage')} | {'text':v.get('text','')[:80]} for v in matches[:10]],'partial':len(matches)>10,'total':len(matches),'scope':'owner_snapshot'}
        tools.append(Tool('idea_search','Find private ideas in the authorized owner snapshot by a short phrase from the original text. Omit query to list the first ten; refine when partial. Read idea_details with the returned ID before proposing an edit or deletion.',
                          {'query':{'description':'Short phrase from the original idea, not the replacement text','max':200}},find_ideas))
    def detail(collection, identifier, capability=False):
        item=next((v for v in collection if v.get('id')==identifier),None)
        if item and capability:
            from guduu_personal.execution import action_protocol
            item=action_protocol.describe(item)
        return {'item':item,'observed_at':tool_data.get('observed_at'),'state':'snapshot' if item else 'not_found'}
    for name,key,description in (
        ('goal_details','goals','Read an owner goal and its ordered steps, evidence and execution snapshot.'),
        ('idea_details','ideas','Read an owner idea from this authorized snapshot.'),
        ('capability_details','capabilities','Read current account capability prerequisites, permissions, limits and recovery. This does not probe a service or grant access.')):
        collection=tool_data.get(key,[])
        if key=='capabilities':collection=collection.get('items',[]) if type(collection) is dict else []
        if collection:
            tools.append(Tool(name,description,{'id':{'description':'Exact ID from the supplied index','required':True,'max':100}},
                lambda args,rows=collection,capability=key=='capabilities':detail(rows,args['id'],capability)))
    history=tool_data.get('history',[])
    if history:
        rows=[{'id':str(i),'content':v['content']} for i,v in enumerate(history) if v.get('role')=='user']
        tools.append(Tool('conversation_search','Search only authorized user text in the current conversation snapshot; this is not all historical chats.',
            {'query':{'description':'Search keywords','required':True,'max':200}},lambda args,rows=rows:{'matches':search(rows,args['query']),'scope':'current_conversation_snapshot'}))
    return tools
