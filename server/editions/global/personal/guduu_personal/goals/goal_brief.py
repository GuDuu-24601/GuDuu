# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Deterministic morning brief over the owner's unfinished goals; no model spend.

The brief groups every unfinished, unpaused, released goal by what it needs next:
the owner's decision or step, steps verified since the previous brief, steps the
assistant is authorized to continue, and goals that are simply still open. It is
composed from saved goal state and verified completion evidence only, so it never
claims work that has no receipt.
"""
import json
import time
from datetime import datetime
from functools import lru_cache
from pathlib import Path
from zoneinfo import ZoneInfo

from guduu_personal.goals import goal_followup

SECTIONS = ('needs_you', 'progress', 'working', 'waiting')
SECTION_LIMIT = 6
TITLE_LIMIT = 80
DETAIL_LIMIT = 140
# Step completions from these sources are verified results; anything else is not
# reported as progress.
VERIFIED_SOURCES = ('user', 'user_toggle', 'user_result_review', 'user_capability_review',
                    'approved_operation_predicate', 'provider_scope')


@lru_cache(maxsize=1)
def strings():
    return json.loads((Path(__file__).with_name('brief_strings.json')).read_text(encoding='utf-8'))


def clip(value, limit):
    value = ' '.join(str(value or '').split())
    return value if len(value) <= limit else value[:limit - 1] + '…'


def previous_brief_at(app, c, actor):
    """Creation time of the latest delivered daily brief, if any."""
    exists = c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='personal_goal_outbox'").fetchone()
    if not exists:
        return None
    for row in c.execute("SELECT id,created,document FROM personal_goal_outbox WHERE actor=? AND state='sent' "
                         "ORDER BY created DESC LIMIT 20", (actor,)):
        if app.unseal(actor, 'goal-notice:' + row['id'], row['document']).get('kind') == 'daily':
            return row['created']
    return None


def classify(app, c, actor, ident, goal, since):
    """Return (section, item) for one unfinished goal."""
    title = clip(goal.get('title'), TITLE_LIMIT)
    item = {'goal': ident, 'thread': goal.get('thread', ''), 'title': title}
    steps = goal.get('milestones', [])
    done = [s for s in steps if s.get('completed') and (s.get('completion_evidence') or {}).get('source') in VERIFIED_SOURCES
            and isinstance((s.get('completion_evidence') or {}).get('at'), (int, float))
            and s['completion_evidence']['at'] > since]
    pending, ready = goal_followup.remaining(goal)
    if not steps:
        return 'needs_you', {**item, 'reason': 'needs_plan'}
    if goal.get('execution', {}).get('state') == 'waiting_input':
        return 'needs_you', {**item, 'reason': 'review_required'}
    if not pending:
        return 'needs_you', {**item, 'reason': 'confirm_outcome', 'criteria': clip(goal.get('completion_criteria'), DETAIL_LIMIT)}
    if goal.get('blocker'):
        return 'needs_you', {**item, 'reason': 'blocked', 'blocker': clip(goal['blocker'], DETAIL_LIMIT)}
    user_step = next((s for s in ready if s.get('owner') == 'user'), None)
    if user_step:
        return 'needs_you', {**item, 'reason': 'your_step', 'step': clip(user_step['title'], DETAIL_LIMIT)}
    if done:
        latest = max(done, key=lambda s: s['completion_evidence']['at'])
        return 'progress', {**item, 'reason': 'step_done', 'step': clip(latest['title'], DETAIL_LIMIT), 'count': len(done)}
    ai_step = next((s for s in ready if s.get('owner') == 'ai' and s.get('operation')), None)
    if ai_step:
        from guduu_personal.goals import goal_automation
        grant, _ = goal_automation.grant(app, c, actor, ident)
        if grant and grant['enabled']:
            return 'working', {**item, 'reason': 'ai_step', 'step': clip(ai_step['title'], DETAIL_LIMIT)}
    next_step = ready[0]['title'] if ready else goal.get('next_step', '')
    return 'waiting', {**item, 'reason': 'next_step', 'step': clip(next_step, DETAIL_LIMIT)}


def compose(app, c, actor, now=None, since=None):
    """Structured brief for the owner's current goals, or None when none are open."""
    from guduu_personal.catalog import launch_policy
    now = time.time() if now is None else now
    schedule = goal_followup.settings(app, c, actor)
    zone = ZoneInfo(schedule['timezone'])
    if since is None:
        since = previous_brief_at(app, c, actor)
    if since is None:
        since = now - goal_followup.DAY
    sections = {name: [] for name in SECTIONS}
    for _, value in goal_followup.rows(app, c, actor):
        goal = value.get('goal')
        if not goal or not goal_followup.unfinished(goal) or launch_policy.goal_blocked(goal):
            continue
        section, item = classify(app, c, actor, value['id'], goal, since)
        item['updated'] = goal_followup.recency(value)
        sections[section].append(item)
    if not any(sections.values()):
        return None
    for items in sections.values():
        items.sort(key=lambda item: (-item['updated'], item['goal']))
        for item in items:
            del item['updated']
    return {'version': 1, 'day': datetime.fromtimestamp(now, zone).date().isoformat(), 'timezone': schedule['timezone'],
            'since': since, 'composed': now, 'sections': sections,
            'counts': {name: len(items) for name, items in sections.items()}}


def render(brief, language):
    table = strings().get(language) or strings()['en']
    lines = [table['heading'].format(day=brief['day'])]
    for name in SECTIONS:
        items = brief['sections'][name]
        if not items:
            continue
        lines.append('')
        lines.append(table[name].format(count=len(items)))
        for item in items[:SECTION_LIMIT]:
            lines.append('• ' + table[item['reason']].format(title=item['title'], step=item.get('step', ''),
                                                             criteria=item.get('criteria', ''),
                                                             blocker=item.get('blocker', '')))
        if len(items) > SECTION_LIMIT:
            lines.append(table['more'].format(count=len(items) - SECTION_LIMIT))
    lines.append('')
    lines.append(table['footer'])
    return '\n'.join(lines)


def model_view(app, c, actor, now=None):
    """Read-only brief for Main AI: the same facts the owner would receive."""
    brief = compose(app, c, actor, now)
    if brief is None:
        return {'state': 'no_open_goals'}
    return {'state': 'ready', 'brief': brief, 'last_delivered_at': previous_brief_at(app, c, actor),
            'scope': 'saved_goal_state_and_verified_step_evidence_not_new_authority'}
