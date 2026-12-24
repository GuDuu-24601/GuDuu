# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Ordinary send adapter for isolated tests and a server-bound development owner.

A turn stores only a reference. The goal, grant and runs are authoritative.
No model, background scheduler, client-selected mode or external transport here.
"""
import re

from guduu_personal.catalog import launch_policy
from guduu_personal.goals import goal_automation as flow
from guduu_personal.goals import goal_delivery_guard, goal_followup, goal_investigation, goal_operations

SOURCES = {
    'gmail': ('gmail.read', 'Gmail 未讀郵件摘要（最多 10 封）'),
    'calendar': ('calendar.list', '主日曆近期日程'),
    'slack': ('slack.list', 'Slack 會話列表'),
    'github': ('github.repositories', 'GitHub 倉庫列表'),
    'dropbox': ('dropbox.list', 'Dropbox 根目錄文件名'),
}
ALIASES = {'\u90ae件': 'gmail', '郵件': 'gmail', '未\u8bfb\u90ae件': 'gmail', '未讀郵件': 'gmail', '\u90ae箱': 'gmail', '郵箱': 'gmail', '日\u5386': 'calendar', '日曆': 'calendar',
           '日程': 'calendar', '近期日程': 'calendar', '谷歌日\u5386': 'calendar', '谷歌日曆': 'calendar'}
CONTROL = re.compile(r'([\u786e確][\u8ba4認][\u6267執]行|[\u786e確][\u8ba4認][\u8ba1計][\u5212劃]|按[\u8ba1計][\u5212劃][\u6267執]行|查看[\u8fdb進]度|[\u8fdb進]度如何|[\u6682暫]停任[\u52a1務]|[\u7ee7繼][\u7eed續][\u6267執]行|[\u7ee7繼][\u7eed續]任[\u52a1務]|查看成果|查看[\u7ed3結]果|重[\u8bd5試][\u8bfb讀]取|取消任[\u52a1務])(?:\s*#?([a-f0-9]{8}))?')
UNAVAILABLE = '任務或來源已變更，無法核驗。請重新檢查授權和計劃。'


def understand(text):
    """Closed vocabulary. Reject unsupported qualifiers instead of widening a read."""
    match = re.fullmatch(r'(?:[\u8bf7請])?(?:[\u5e2e幫]我|[\u4e3a為]我|[\u7ed9給]我)?(?:查看|整理|[\u6c47匯][\u603b總]|[\u68c0檢]查|列出|[\u8bfb讀]取|看看|查[\u8be2詢])'
                         r'(?:一下)?(?:我的)?(.+?)(?:，?(?:生成[\u62a5報]告|做成[\u62a5報]告|整理成[\u62a5報]告|先[\u7ed9給]我[\u8ba1計][\u5212劃]))?', text)
    if not match:
        return []
    steps = []
    for part in re.split(r'和|以及|[\u4e0e與]|、|，|然[\u540e後]|再|,', match[1].lower()):
        label = part.strip()
        key = ALIASES.get(label, label)
        if key not in SOURCES:
            return []
        name, title = SOURCES[key]
        if any(s['operation']['name'] == name for s in steps):
            return []
        op = dict(name=name, arguments={'path': '/'} if key == 'dropbox' else {}, acceptance='read_ready')
        if not goal_operations.valid(op):
            return []
        steps.append(dict(title=title, criteria='取得完整只讀回執', owner='ai',
                          depends_on=[len(steps)-1] if steps else [], operation=op))
    return steps


COUNT = re.compile(r'(?:[\u8bf7請])?(?:[\u5e2e幫]我)?(?:用AI核[\u9a8c驗]|[\u7edf統][\u8ba1計]|查看|查[\u8be2詢]|[\u6570數]一下)(?:一下)?(?:我的|我可[\u89c1見]的)?(?:GitHub)?[\u4ed3倉][\u5e93庫](?:[\u603b總][\u6570數]|[\u6570數]量|有多少[\u4e2a個])', re.I)


def resident(app, actor):
    from guduu_personal.chat.multi_executor import enabled
    return bool(actor and (getattr(app, 'resident_chat_actor', None) == actor or enabled(app, actor))
                and goal_operations.simulation(app) is None)


def request_steps(text):
    if COUNT.fullmatch(text.replace(' ', '')):
        return [dict(title='統計 GitHub 可見倉庫數量', criteria='完整數量回執', owner='ai', depends_on=[],
                     operation=dict(name='github.repositories', arguments={}, acceptance='read_ready'))]
    return understand(text)


def accepts(text):
    value = text.rstrip('。！？?!')
    return bool(CONTROL.fullmatch(value) or request_steps(value))


def managed(app):
    return bool(getattr(getattr(app, 'read_executor', None), 'managed', False))


def controls(c, actor, thread, text):
    """A command such as 確認執行 belongs here only when this thread has an executor task."""
    return bool(CONTROL.fullmatch(text.rstrip('。！？?!')) and c.execute(
        'SELECT 1 FROM resident_tasks WHERE actor=? AND thread=?', (actor, thread)).fetchone())


def source(app, c, actor, thread, ident):
    live = resident(app, actor)
    if not live and goal_operations.simulation(app) is None:
        raise ValueError('adapter')
    row, record = flow.load(app, c, actor, ident)
    goal = (record or {}).get('goal') or {}
    if not row or not goal.get('chat_resident' if live else 'chat_simulation') or goal.get('thread') != thread or not flow.source_available(c, actor, goal):
        raise ValueError('source')
    turn = c.execute("SELECT document FROM turns WHERE actor=? AND thread=? AND id=? AND status='succeeded'",
                     (actor, thread, goal['source_turn'])).fetchone()
    original = app.unseal(actor, goal['source_turn'], turn['document']) if turn else {}
    from guduu_personal.chat.multi_executor import enabled, eligible
    if enabled(app, actor) and not eligible(app, actor, app.account(c, actor)):
        raise ValueError('permission')
    if (original.get('goal_receipt') != ident or original.get('read_plan') != flow.fingerprint(goal)
            or launch_policy.goal_blocked(goal) or not app.account(c, actor).get('enabled')):
        raise ValueError('plan')
    return row, goal, original


def report(app, c, actor, ident, goal, grant, approved):
    evidence = goal.get('completion_evidence', {})
    if (evidence.get('source') != 'approved_plan_receipts' or evidence.get('grant') != grant
            or evidence.get('plan') != approved['plan']):
        raise ValueError('completion')
    reads = goal_delivery_guard.verify(app, c, actor, ident, goal, grant, approved, investigation=True)
    if goal.get('chat_resident'):
        lines = []
        for read in reads:
            data = read['result']
            count = data.get('count')
            if type(count) is not int or count < 0 or data.get('partial') is not False:
                raise ValueError('incomplete')
            lines.append(f"{read['step']} · {count} 項 · 回執 {read['id'][:8]}")
        return dict(summary='\n'.join(lines), evidence_ids=[r['id'] for r in reads])
    lines = []
    for read in goal_investigation.model_receipts(reads):
        items = read['result'].get('items')
        if not isinstance(items, list):
            raise ValueError('result')
        labels = []
        for item in items[:3]:
            label = next((item[k] for k in ('subject','title','name','summary','full_name')
                          if isinstance(item, dict) and isinstance(item.get(k), str)), '')
            if label and label != 'Account authentication notice':
                labels.append(re.sub(r'[<>`\[\]\x00-\x1f]', ' ', label)[:100])
        lines.append(f"{read['step']} · {len(items)} 項 · 回執 {read['id'][:8]}\n" + '、'.join(labels))
    data = dict(summary='\n'.join(lines), evidence_ids=[r['id'] for r in reads], followups=[])
    return goal_investigation.verified_report(data, reads)


def project(app, c, actor, thread, doc):
    """Render at read time. Never copy private source labels into chat history."""
    live = resident(app, actor)
    label = '任務' if live else '模擬任務'
    ident = doc['goal_receipt']
    try:
        _, goal, _ = source(app, c, actor, thread, ident)
        gr, gd = flow.grant(app, c, actor, ident)
        steps = goal['milestones']
        card = dict(goal=ident, simulation=not live, completed=sum(s['completed'] for s in steps),
                    total=len(steps), steps=[dict(title=s['title'], completed=s['completed']) for s in steps])
        prefix = f"{label} #{ident[:8]} · {card['completed']}/{len(steps)}\n"
        if not gr:
            if live:
                details = '\n'.join(f"{i}. {s['title']}" for i,s in enumerate(steps,1))
                return f"任務 #{ident[:8]} · 等待確認。\n{details}\n{terms(goal)}回覆「確認執行 #{ident[:8]}」開始。", dict(card, state='proposed')
            return f"{label} #{ident[:8]} · 等待確認。\n" + '\n'.join(
                f"{i}. {s['title']}" for i,s in enumerate(steps,1)
            ) + f"\n只讀核驗後返回來源清單。無模型費用，不外發。回覆「確認執行 #{ident[:8]}」開始。", dict(card, state='proposed')
        if live and not gr['enabled'] and goal.get('execution', {}).get('state') == 'stopped':
            return prefix + '權限已變更，任務已停止。重新連接後請新建任務並確認計劃。', dict(
                card, state='stopped', reason='scope_changed')
        if (gd['plan'] != flow.fingerprint(goal) or not all(
                gd['bindings'].get(step['id'], '').startswith('simulation:') != live
                and goal_operations.binding(app, actor, step['operation']) == gd['bindings'][step['id']]
                for step in steps)):
            raise ValueError('changed')
        if goal['status'] == 'completed':
            verified = report(app, c, actor, ident, goal, gr['id'], gd)
            if live:
                from . import resident_tasks
                note, state = resident_tasks.status(c, actor, ident, goal, verified)
                return prefix + verified['summary'] + note, dict(card, state=state, evidence_ids=verified['evidence_ids'])
            return prefix + '已核驗，僅展示各來源前 3 個可見標題。\n' + verified['summary'], dict(
                card, state='delivered', evidence_ids=verified['evidence_ids'])
        if not gr['enabled']:
            return prefix + '授權已停止。', dict(card, state='stopped')
        if goal['status'] == 'paused':
            return prefix + '已暫停。回覆「繼續執行」可續跑。', dict(card, state='paused')
        states = {r[0] for r in c.execute('SELECT state FROM personal_goal_runs WHERE actor=? AND goal=? AND grant_id=?',
                                          (actor, ident, gr['id']))}
        if live and states & {'uncertain','failed'}:
            from guduu_personal.connectors import read_diagnostics as diag
            run = c.execute("""SELECT id,state,document FROM personal_goal_runs
                WHERE actor=? AND goal=? AND grant_id=? AND state IN ('uncertain','failed')
                ORDER BY updated DESC LIMIT 1""",(actor,ident,gr['id'])).fetchone()
            data = app.unseal(actor,'goal-run:'+run['id'],run['document'])
            code = data.get('reason')
            if code == 'unknown_after_dispatch':
                code = 'interrupted'
            hint = diag.HINTS.get(code,'本次讀取未能覈實。')
            if code in ('connection','access_denied','scope_changed','review_required'):
                hint += '恢復授權後請新建計劃。'
            else:
                hint += f'已停止，核對後可回覆「重試讀取 #{ident[:8]}」。'
            return prefix + hint, dict(card,state=run['state'],reason=code if code in diag.HINTS else 'unconfirmed')
        if 'uncertain' in states:
            return prefix + '上次讀取結果未知，已停止。核對後可明確回覆「重試讀取」。', dict(card, state='uncertain')
        if 'failed' in states:
            return prefix + '讀取失敗，檢查權限和網絡後可回覆「重試讀取」。', dict(card, state='failed')
        if states & {'awaiting_review','suspended'} or goal.get('execution', {}).get('state') == 'waiting_input':
            return prefix + '等待核驗，未交付。', dict(card, state='blocked')
        pending = next((s['title'] for s in steps if not s['completed']), '最終核驗')
        return prefix + '計劃已確認，當前步驟為' + pending, dict(card, state='active')
    except (ValueError, KeyError, TypeError, RuntimeError):
        return UNAVAILABLE, dict(goal=ident, state='unavailable', simulation=not live)


def control(app, c, actor, thread, identity, text, command, ident):
    row, goal, original = source(app, c, actor, thread, ident)
    gr, gd = flow.grant(app, c, actor, ident)
    if command in ('查看\u8fdb度', '查看進度','\u8fdb度如何', '進度如何','查看成果','查看\u7ed3果', '查看結果'):
        return
    if goal['status'] == 'completed':
        raise ValueError('finished')
    launch_policy.guard_action(app, {'action': 'goal_automation_retry' if command in ('重\u8bd5\u8bfb取', '重試讀取') else 'goal_automation'})
    if command in ('\u786e\u8ba4\u8ba1划', '確認計劃','\u786e\u8ba4\u6267行', '確認執行','按\u8ba1划\u6267行', '按計劃執行'):
        if goal.get('chat_resident') and goal['chat_scope'] != [
                goal_operations.binding(app, actor, step['operation']) for step in goal['milestones']]:
            raise ValueError('scope')
        if gr or row['revision'] != original['plan_revision']:
            raise ValueError('stale')
        app.resident_confirm = True
        flow.approve(app, actor, dict(action='goal_automation', goal=ident, revision=row['revision'],
                                    enabled=True, max_actions=len(goal['milestones']), finish='all_verified'))
        return
    if not gr or not gr['enabled'] or gd['plan'] != original['read_plan']:
        raise ValueError('grant')
    if command in ('取消任\u52a1', '取消任務'):
        flow.approve(app, actor, dict(action='goal_automation', goal=ident, revision=row['revision'],
                     expected_grant=gr['id'], enabled=False, max_actions=gd['max_actions'], finish=gd['finish']))
        return
    if command in ('重\u8bd5\u8bfb取', '重試讀取'):
        runs = c.execute("""SELECT id FROM personal_goal_runs WHERE actor=? AND goal=? AND grant_id=?
                            AND state IN ('uncertain','failed')""", (actor, ident, gr['id'])).fetchall()
        if len(runs) != 1:
            raise ValueError('retry')
        flow.retry_read(app, actor, dict(action='goal_automation_retry', run=runs[0][0],
                                         revision=row['revision'], consent=True))
        return
    pause = command in ('\u6682停任\u52a1', '暫停任務')
    if goal['status'] != ('active' if pause else 'paused'):
        raise ValueError('state')
    if not pause:
        for step in goal['milestones']:
            if goal_operations.binding(app, actor, step['operation']) != gd['bindings'][step['id']]:
                raise ValueError('scope')
    decision = dict(action='pause' if pause else 'resume', id=ident, revision=row['revision'],
                    title=goal['title'], evidence=text, next_step='')
    if goal_followup.apply(app, c, actor, thread, identity, text, decision) != ident:
        raise ValueError('update')
    if not pause:
        _, saved = flow.load(app, c, actor, ident)
        saved['goal']['followup_enabled'] = False
        goal_followup.save(app, c, actor, saved)


def terms(goal):
    return '只讀，僅返回數量。' + ('將匯總數量交給模型核驗一次，按實際 Token 扣費。' if goal.get('chat_review') else '不調用模型。')


def send(host, c, actor, account, identity, text):
    """Run inside the normal send transaction with the authenticated owner."""
    live = resident(host, actor)
    from guduu_personal.chat.multi_executor import enabled, eligible
    if enabled(host, actor) and not eligible(host, actor, account):
        raise host.Rejected("FORBIDDEN", 403)
    label = '任務' if live else '模擬任務'
    if not live and goal_operations.simulation(host) is None:
        raise host.Rejected('NOT_READY', 409)
    app = flow.TransactionHost(host, c)
    thread = account['thread']
    if c.execute("SELECT 1 FROM turns WHERE actor=? AND status='pending'", (actor,)).fetchone():
        raise app.Rejected('NOT_READY', 409)
    if not account.get('enabled') or account.get('ai_data_withdrawn') or app.identify() != actor:
        raise app.Rejected('NOT_READY', 409)
    normalized = text.rstrip('。！？?!')
    command = CONTROL.fullmatch(normalized)
    doc = dict(text=text, model='GuDuu', provider=account['source'], skills_revision=account.get('skills_revision',0),
               reply='請說明要查看的來源，如「幫我匯總未讀郵件和日程」。模擬環境只讀，不執行發送或修改。')
    if command:
        ids = set()
        for turn in c.execute("SELECT id,document FROM turns WHERE actor=? AND thread=? AND status='succeeded'",
                              (actor, thread)):
            prior = app.unseal(actor, turn['id'], turn['document'])
            if prior.get('read_plan') and prior['goal_receipt'].startswith(command[2] or ''):
                ids.add(prior['goal_receipt'])
        if len(ids) != 1:
            doc['reply'] = '請指定當前會話中的任務編號，例如「查看進度 #1234abcd」。'
        else:
            ident = ids.pop()
            try:
                control(app, c, actor, thread, identity, text, command[1], ident)
            except ValueError:
                raise app.Rejected('CHANGED', 409) from None
            doc.update(goal_receipt=ident, chat_read=True, reply=f'{label} #{ident[:8]} · {command[1]}')
    elif steps := (request_steps(normalized) if live else understand(normalized)):
        launch_policy.guard_action(app, {'action':'goal_automation'})
        title = '匯總' + '、'.join(s['title'].split('（')[0] for s in steps)
        title += ' · ' + identity[:8]
        decision = dict(action='create', id='', revision='', title=title, evidence=text, next_step='',
                        completion_criteria=('僅返回已核驗數量' if live else '逐項核驗只讀回執並在原會話展示來源清單'), steps=steps)
        ident = goal_followup.apply(app, c, actor, thread, identity, text, decision)
        if not ident:
            raise app.Rejected('NOT_READY', 409)
        row, record = flow.load(app, c, actor, ident)
        goal = record['goal']
        if goal.get('source_turn') != identity or goal.get('thread') != thread:
            raise app.Rejected('CHANGED', 409)
        goal.update(chat_simulation=not live, followup_enabled=False)
        if live:
            goal.update(chat_resident=True, chat_review='用ai核驗' in normalized.lower().replace(' ', ''))
            try:
                goal['chat_scope'] = [goal_operations.binding(app, actor, s['operation']) for s in steps]
            except ValueError:
                raise app.Rejected('CONNECTION_REQUIRED', 409) from None
        goal_followup.save(app, c, actor, record)
        row, record = flow.load(app, c, actor, ident)
        plan = '\n'.join(f"{i}. {step['title']}" for i,step in enumerate(steps,1))
        doc.update(goal_receipt=ident, chat_read=True, read_plan=flow.fingerprint(goal), plan_revision=row['revision'],
                   reply=f"{label} #{ident[:8]} · 只讀計劃\n{plan}\n核驗後返回來源清單。無模型費用，不外發。回覆「確認執行 #{ident[:8]}」開始。")
        if live:
            doc['reply'] = f"任務 #{ident[:8]} · 只讀計劃\n{plan}\n{terms(goal)}"
            c.execute("INSERT INTO resident_tasks(actor,goal,thread) VALUES(?,?,?)", (actor, ident, thread))
    if app.identify() != actor:
        raise app.Rejected('LOGIN_REQUIRED', 401)
    c.execute('INSERT INTO turns VALUES (?,?,?,?,?,?)', (actor, identity, thread, 'succeeded', app.time.time(),
                                                        app.seal(actor, identity, doc)))
    meta = app.thread_meta(c, actor, thread)
    if not meta['title']:
        meta.update(title=text[:48], title_source='excerpt')
    c.execute('UPDATE conversations SET updated=?,document=? WHERE actor=? AND id=?',
              (app.time.time(), app.seal(actor,'thread:'+thread,meta),actor,thread))
    return app.jsonify(app.snapshot(c, actor))
