# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Offline rebuild from retained owner-scoped receipts. No chat text or account identifiers in output."""
from collections import Counter, defaultdict
from hashlib import sha256
from pathlib import Path

from . import FIELD, policy

if (Path(__file__).parent/'shadow_scoring.py').exists():
    from . import shadow_scoring as score
    from .channel_request import request_id
else:
    from guduu_personal.models import shadow_scoring as score
    from guduu_personal.channel.channel_request import request_id


def rebuild(rows, lookup, review=None):
    """The optional reviewer resolves a separately authorized, bound outcome locally."""
    groups = defaultdict(list)
    statuses, reasons, counts = Counter(), Counter(), Counter()
    seen = set()
    for task, status, meta in rows:
        if not meta:
            continue
        choice = policy.projection(meta.get('decision'))
        if not choice or task in seen or meta['kind'] not in policy.TASK_TYPES:
            raise ValueError('invalid shadow evidence')
        seen.add(task)
        reasons[choice['reason']] += 1
        statuses[status if status in ('sent','unknown','generated','delivery_unknown','discarded') else 'other'] += 1
        if choice['candidate'] is None:
            counts['held'] += 1
            continue
        counts['eligible'] += 1
        if choice['current']!=choice['candidate'] or choice['strategy']!='single':
            counts['different'] += 1
        lines = list(lookup(task))
        primary = [x for x in lines if x['purpose']=='channel-mention']
        if (len(primary)!=1 or primary[0]['id']!=meta['attempt']
            or sha256(primary[0]['model'].encode()).hexdigest()!=meta['model']
            or len({x['id'] for x in lines})!=len(lines)
            or any(x['status']!='settled' or type(x['charged']) is not int or x['charged']<0
                   for x in lines)):
            counts['unresolved'] += 1
            continue
        cost = primary[0]['charged']
        counts['known_units'] += cost
        counts['selection_units'] += sum(x['charged'] for x in lines if x['purpose']=='skill_selection')
        counts['settled'] += 1
        grade = review(task,meta['attempt'],meta['version']) if review else None
        if grade is not None and (grade not in score.GRADES or (grade in ('D','B') and status!='sent')):
            raise ValueError('invalid grade')
        route = score.Route(choice['current'],'single',meta['model'])
        key = (meta['version'],meta['kind'],route.tier,route.model)
        groups[key].append(score.Observation(task,1,meta['kind'],route,grade,meta['ms'],cost,meta['version']))
    summaries = []
    for key, samples in sorted(groups.items()):
        reviewed = [o for o in samples if o.grade is not None]
        # Keep the P1.2 latency/cost terms separate from its delivery and availability terms.
        efficiency = [score.efficiency(o)
                      for o in samples]
        summaries.append(dict(policy=key[0],kind=key[1],tier=key[2],model_digest=key[3],
                              calls=len(samples),reviewed=len(reviewed),
                              efficiency_of_20=round(sum(efficiency)/len(samples),4),
                              shortfall=max(0,score.MIN_TASKS-len(reviewed)),
                              profile=score.profile(reviewed)))
    return dict(mode=policy.VERSION,observed=len(seen),statuses=dict(statuses),reasons=dict(reasons),
                totals=dict(counts),groups=summaries,switched=0,estimated_savings=None,
                measured_savings=None,blocker='no_matched_counterfactual')


def report(actor, personal, ledger, decode, since):
    def rows():
        for room,event,status,blob in personal.execute(
                'SELECT room,event,status,document FROM personal_channel_replies WHERE actor=? AND created>=? '
                'AND EXISTS (SELECT 1 FROM personal_channel_bindings b WHERE b.actor=? AND b.room=personal_channel_replies.room)',
                (actor,since,actor)):
            task = request_id(room,event)
            yield task,status,decode(actor,task,blob).get(FIELD)
    def lookup(task):
        return ledger.execute("SELECT id,purpose,model,status,charged FROM paid_calls WHERE owner=? AND task=? "
                              "AND purpose IN ('channel-mention','skill_selection')",(actor,task))
    return rebuild(rows(),lookup)
