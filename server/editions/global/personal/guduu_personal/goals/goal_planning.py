# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Separately metered goal extraction, after the lightweight route is durable."""
import re
from guduu_personal.context import conversation_judgment
from guduu_personal.goals import goal_operations
from judgment_schema import GOAL_FIELDS
from guduu_personal.execution import execution_trace as _trace


def plan_services(text):
    """A review-first request may enter the planner, never a task-channel handoff."""
    review = re.search(
        r"\b(?:plan for (?:my )?approval|after I approve (?:the|this) plan)\b"
        r"|(?:先.{0,12}(?:審核|\u5ba1核|確認|\u786e\u8ba4).{0,8}(?:計畫|計劃|\u8ba1划|方案)|(?:計畫|計劃|\u8ba1划|方案).{0,12}(?:審核|\u5ba1核|確認|\u786e\u8ba4))",
        text, re.I)
    if not review:
        return set()
    providers = {name.split('.')[0] for name, spec in goal_operations.catalogue().items()
                 if spec['predicate'] == 'read_ready'}
    providers.discard('google')
    providers.add('youtube')
    return {name for name in providers
            if re.search(r'(?<![a-z0-9_])' + re.escape(name) + r'(?![a-z0-9_])', text, re.I)}


def requests_connector_plan(text):
    return len(plan_services(text)) >= 2


def preview(decision, text):
    """Only a validated plan for the requested reads can reach the review surface."""
    from guduu_personal.goals.goal_followup import valid
    from guduu_personal.goals.goal_investigation import eligible
    goal = (decision or {}).get('goal')
    if not goal or not valid(goal) or goal['action'] not in ('draft', 'create') or goal['evidence'] not in text:
        return None
    steps = goal.get('steps', [])
    if not eligible({'milestones': steps}) or any(step['owner'] != 'ai' for step in steps):
        return None
    names = {step['operation']['name'] for step in steps}
    services = {'youtube' if name == 'google.youtube' else name.split('.')[0] for name in names}
    if services != plan_services(text):
        return None
    return {'goal': {**goal, 'action': 'draft', 'id': '', 'revision': ''}}


@_trace.timed("judgment_preview")
def previous_preview(app, c, actor, thread, turn):
    row = c.execute("""SELECT prior.id, prior.status, prior.document
                       FROM turns anchor JOIN turns prior
                       ON prior.actor=anchor.actor AND prior.thread=anchor.thread
                       AND prior.rowid<anchor.rowid
                       WHERE anchor.actor=? AND anchor.thread=? AND anchor.id=?
                       ORDER BY prior.rowid DESC LIMIT 1""",
                    (actor, thread, turn)).fetchone()
    if not row or row['status'] != 'succeeded':
        return None
    source = app.unseal(actor, row['id'], row['document'])
    if not source.get('connector_plan_preview') or source.get('goal_context_changed'):
        return None
    decision = preview(source.get('goal_planning'), source['text'])
    return (row['id'], decision['goal']) if decision else None


def restore_request(text):
    return re.fullmatch(r"(?:restore the reviewed steps for|恢復已審核步驟[：:]|恢\u590d已\u5ba1核步\u9aa4[：:])\s*(.+)", text.strip(), re.I)


@_trace.timed("judgment_preview")
def restorable_preview(app, c, actor, thread, title):
    """Recover only the untouched goal created immediately after its reviewed draft."""
    from guduu_personal.goals.goal_followup import rows, normalized
    matches = [(r, item) for r, item in rows(app, c, actor)
               if item.get('goal') and normalized(item['goal']['title']) == normalized(title)]
    if len(matches) != 1:
        return None
    row, item = matches[0]
    goal = item['goal']
    source = goal.get('source_turn')
    if (goal.get('thread') != thread or goal.get('status') != 'active' or not source
            or goal.get('last_turn') != source or goal.get('plan_history')
            or any(s.get('completed') or s.get('operation') for s in goal.get('milestones', []))):
        return None
    for table in ('personal_goal_runs', 'personal_goal_grants'):
        if c.execute(f'SELECT 1 FROM {table} WHERE actor=? AND goal=? LIMIT 1', (actor, item['id'])).fetchone():
            return None
    created = c.execute('SELECT status,document FROM turns WHERE actor=? AND thread=? AND id=?',
                        (actor, thread, source)).fetchone()
    if not created or created['status'] != 'succeeded' or app.unseal(actor, source, created['document']).get('goal_receipt') != item['id']:
        return None
    draft = previous_preview(app, c, actor, thread, source)
    if (not draft or normalized(draft[1]['title']) != normalized(title)
            or draft[1]['completion_criteria'] != goal.get('completion_criteria')):
        return None
    return draft[0], {**draft[1], 'action':'replan', 'id':item['id'], 'revision':row['revision']}


def unavailable_preview(language):
    return {
        'zh': '未能核對這份跨服務計畫的讀取步驟。請說明各服務要讀取的範圍。這次沒有執行讀取。',
        'ja': 'サービスごとの読み取り手順を確認できませんでした。各サービスで読み取る範囲を指定してください。読み取りは実行していません。',
        'ko': '서비스별 읽기 단계를 확인할 수 없었습니다. 각 서비스에서 읽을 범위를 알려 주세요. 읽기는 실행되지 않았습니다.',
    }.get(language, 'I could not verify a read plan covering the requested services. Please specify the scope for each source. No reads were executed.')


def manual_revision(text, goals):
    """Bind an explicit single-step replacement to the stored goal and revision."""
    match = re.match(r"^\s*(?:please\s+)?(?:replan|revise) this goal[,：:]\s*|^\s*(?:重新規劃|重新\u89c4划|修訂|修\u8ba2)(?:這個|\u8fd9\u4e2a)?(?:目標|目\u6807)[，：:]\s*", text, re.I)
    if not match:
        return None
    rest = text[match.end():]
    matches = [g for g in goals or [] if g.get('title') and
               re.match(re.escape(g['title']) + r"(?=[.。；;，,：:]|$)", rest, re.I)]
    if len(matches) != 1:
        return None
    goal = matches[0]
    if goal.get('status') != 'active' or (goal.get('execution') or {}).get('state') != 'waiting_input':
        return None
    if sum(not step.get('completed') for step in goal.get('steps', [])) != 1:
        return None
    instruction = re.search(
        r"(?:^|[.。]\s*)(?:replace only the unfinished step with a manual step for me to\s+|"
        r"(?:只將|只\u5c06|只把)(?:尚未完成|未完成)的步驟(?:改為|改成)由我|"
        r"(?:只\u5c06|只把)(?:尚未完成|未完成)的步\u9aa4(?:改\u4e3a|改成)由我)([^.。!?！？\n]{1,150})[.。]",
        rest[len(goal['title']):], re.I)
    if not instruction:
        return None
    # Only the explicit save-for-review command takes this shortcut. Let the
    # full planner interpret additional conditions, hypothetical edits, or negation.
    tail = rest[len(goal['title']):][instruction.end():].strip()
    if not re.fullmatch(r'(?:save the revised plan for review(?:, explain the change, and wait)?[.]'
                        r'(?:\s*do not run any operation or repeat either read[.])?|'
                        r'(?:保存|儲存)(?:修訂後|修\u8ba2\u540e|新版)(?:計畫|[\u8ba1計][\u5212劃]|方案)(?:以供|等待)(?:審核|\u5ba1核)[。])',
                        tail, re.I):
        return None
    prefix = rest[len(goal['title']):][:instruction.start()]
    if re.search(r"\b(?:if|unless|instead|never|don.t|do not|without saving)\b|不要|除非|如果", prefix, re.I):
        return None
    task = instruction.group(1).strip()
    if not task:
        return None
    step = dict(title=task, criteria=task, owner='user', depends_on=[])
    return dict(action='replan', id=goal['id'], revision=goal['revision'], title=goal['title'],
                evidence=instruction.group().strip().lstrip('.。').strip(), next_step=task,
                completion_criteria=goal['completion_criteria'], steps=[step])


def reviewed_read_steps(goal):
    """The evidence synthesis has its own grant and meter after the reads."""
    from guduu_personal.goals.goal_followup import valid
    from guduu_personal.goals.goal_investigation import eligible
    if not goal or not valid(goal) or goal['action'] not in ('create', 'draft'):
        return goal
    steps = goal['steps']
    reads, final = steps[:-1], steps[-1]
    if not eligible({'milestones': reads}) or any(step['owner'] != 'ai' for step in steps):
        return goal
    if set(final['depends_on']) != set(range(len(reads))):
        return goal
    if not any(final.get('operation') == step['operation'] for step in reads):
        return goal
    if not re.match(r'^(?:compare|summari[sz]e|synthesi[sz]e|彙整|[\u6c47匯][\u603b總]|比較|比\u8f83)', final['title'], re.I):
        return goal
    if not re.search(r'\breport\b|報告|\u62a5告', final['title'] + ' ' + final['criteria'], re.I):
        return goal
    return {**goal, 'steps': reads}


def plan(settings, text, history, goals, ideas, source_context=None, source_files=()):
    replacement = manual_revision(text, goals) if not source_files and not source_context else None
    if replacement:
        return {'goal': replacement}
    value = conversation_judgment.choose(settings, text, history, goals=goals,
                                          ideas=ideas, planning_only=True, source_context=source_context, source_files=source_files)
    if value is None or not GOAL_FIELDS.intersection(value):
        return None
    result = {key: value[key] for key in GOAL_FIELDS if key in value}
    if result.get('goal'):
        result['goal'] = reviewed_read_steps(result['goal'])
    return result
