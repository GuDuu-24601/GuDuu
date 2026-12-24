# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Owner-confirmed immutable text snapshots. Never reads private memory or chat history.

The SQLite writer lock serializes revoke with the worker's final delivery. A share
is bound to one task, room, and membership/lifecycle epoch, never a room name alone.
"""
import re
import time
import uuid

from guduu_personal.privacy import privacy_http as httpx
from guduu_personal.channel import channel_identity
from guduu_personal.channel import cooperation_channel
from guduu_personal.memory import task_memory

HELP = '請說：共享資料到「任務名稱」：要共享的完整文字。我會先列出範圍與可見成員，確認前不會提供給任務。查看清單可說「查看共享資料」；撤銷可說「撤銷共享 編號」。'
SECRET = re.compile(r'(?i)(password|api.?key|access.?token|secret|密[\u7801碼\u94a5鑰]|\u9a8c\u8bc1\u7801|驗證碼|sk-[a-z0-9]|\b\d{12,}\b)')


def install(c):
    c.execute('''CREATE TABLE IF NOT EXISTS personal_task_shares (
        actor TEXT NOT NULL, id TEXT NOT NULL, task TEXT NOT NULL,
        document TEXT NOT NULL, PRIMARY KEY(actor,id))''')
    c.execute('CREATE INDEX IF NOT EXISTS task_shares_scope ON personal_task_shares(actor,task)')


def read(c, app, actor, identifier):
    row = c.execute('SELECT document FROM personal_task_shares WHERE actor=? AND id=?', (actor, identifier)).fetchone()
    return app.unseal(actor, 'task-share:' + identifier, row['document']) if row else None


def save(c, app, actor, doc):
    c.execute('INSERT OR REPLACE INTO personal_task_shares VALUES (?,?,?,?)',
              (actor, doc['id'], doc['task'], app.seal(actor, 'task-share:' + doc['id'], doc)))


def material(c, app, actor, context, room):
    """Called with a caller-owned transaction, including the final delivery lock."""
    if not context:
        return {'epoch': None, 'items': []}
    rows = c.execute('SELECT id,document FROM personal_task_shares WHERE actor=? AND task=? ORDER BY id',
                     (actor, context['task']['task_id'])).fetchall()
    docs = [app.unseal(actor, 'task-share:' + r['id'], r['document']) for r in rows]
    # Tombstones remain part of the epoch, so even empty-after-revoke invalidates history.
    epoch = task_memory.digest([(d['id'], d['version'], d['state']) for d in docs if d['state'] != 'pending'])
    items = [{'id': d['id'], 'text': d['text'], 'confirmed': d['confirmed'],
              'source': '本人在私人對話中明確選定並確認的文字快照'}
             for d in docs if d['state'] == 'active' and d['room'] == room and d['scope'] == context['scope']]
    return {'epoch': epoch, 'items': items}


def parse(text):
    if type(text) is not str:
        return None
    text = text.strip()
    if text in ('查看共享\u8d44料', '查看共享資料', '共享\u8d44料', '共享資料'):
        return ('list', None)
    match = re.fullmatch(r'(\u786e\u8ba4|確認|撤\u9500|撤銷)共享\s+([a-f0-9]{12})[。！!]?', text)
    if match:
        return ('confirm' if match[1] in ('\u786e\u8ba4', '確認') else 'revoke', match[2])
    match = re.fullmatch(r'(?:共享[\u8d44資]料到|把以下[\u8d44資]料共享[\u7ed9給]|把以下文字共享[\u7ed9給])\s*[「“"](.{1,120}?)[」”"]\s*[:：]\s*([\s\S]+)', text)
    if match:
        return ('prepare', (match[1].strip(), match[2].strip()))
    if re.match(r'^(?:\u786e\u8ba4共享|確認共享|撤\u9500共享|撤銷共享|共享[\u8d44資]料|把以下[\u8d44資]料共享|把以下文字共享)', text):
        return ('help', None)
    return None


def validate(c, app, actor, body):
    allowed = {'action', 'revision', 'thread', 'id', 'text', 'consent'}
    if set(body) not in (allowed, allowed | {'attachments'}) or body.get('consent') is not True:
        raise app.Rejected('INVALID_REQUEST')
    if type(body.get('id')) is not str or not re.fullmatch('[a-f0-9]{32}', body['id']) or type(body.get('text')) is not str or len(body['text']) > 4000:
        raise app.Rejected('INVALID_REQUEST')
    a = app.account(c, actor)
    if a['revision'] != body['revision'] or a['thread'] != body['thread']:
        raise app.Rejected('CHANGED', 409)
    app.thread_meta(c, actor, a['thread'])
    row = c.execute('SELECT * FROM turns WHERE actor=? AND id=?', (actor, body['id'])).fetchone()
    if row:
        old = app.unseal(actor, row['id'], row['document'])
        if row['thread'] != body['thread'] or old['text'] != body['text'] or not old.get('task_share_command') or body.get('attachments', []) != old.get('attachment_ids', []):
            raise app.Rejected('REQUEST_CONFLICT', 409)
        return a, True
    if c.execute("SELECT 1 FROM turns WHERE actor=? AND status='pending'", (actor,)).fetchone():
        raise app.Rejected('NOT_READY', 409)
    return a, False


def receipt(c, app, actor, body, reply):
    doc = {'text': body['text'], 'reply': reply, 'model': '', 'provider': 'task-sharing',
           'task_share_command': True, 'attachment_ids': body.get('attachments', [])}
    c.execute('INSERT INTO turns VALUES (?,?,?,?,?,?)',
              (actor, body['id'], body['thread'], 'succeeded', time.time(), app.seal(actor, body['id'], doc)))
    meta = app.thread_meta(c, actor, body['thread'])
    if not meta['title']:
        meta['title'] = body['text'][:48]
    c.execute('UPDATE conversations SET updated=?,document=? WHERE actor=? AND id=?',
              (time.time(), app.seal(actor, 'thread:' + body['thread'], meta), actor, body['thread']))
    return app.snapshot(c, actor)


def live_context(app, actor, room):
    # Real owner session, not a room ID or a client-supplied user identity.
    with httpx.Client(timeout=8, trust_env=False, follow_redirects=False,
                      headers={'Authorization': app.request.headers.get('Authorization', '')}) as http:
        response = http.get(app.MATRIX + '/_matrix/client/v3/account/whoami')
        response.raise_for_status()
        owner = response.json()['user_id']
        robot = channel_identity.credential(app, actor, owner)['user_id']
        context = task_memory.context(app, http, actor, owner, robot, room)
        if not context:
            raise ValueError('TASK_UNAVAILABLE')
        return context


def handle(app, actor, body):
    operation, value = parse(body['text'])
    target = None
    context = None
    reply = None
    with app.database() as c:
        install(c)
        a, replay = validate(c, app, actor, body)
        if replay:
            return app.snapshot(c, actor)
        if body.get('attachments'):
            reply = '本次只共享你明確貼出的文字，不會共享附件。' + HELP
        elif operation == 'help':
            reply = HELP
        elif operation == 'list':
            rows = c.execute('SELECT id FROM personal_task_shares WHERE actor=? ORDER BY rowid DESC LIMIT 30', (actor,)).fetchall()
            docs = [read(c, app, actor, r['id']) for r in rows]
            labels = {'pending': '待確認（30 分鐘有效）', 'active': '已確認（僅限原成員與任務範圍）', 'revoked': '已撤銷'}
            reply = '\n'.join(d['id'] + ' · ' + d['name'] + ' · ' + ('預覽已過期' if d['state'] == 'pending' and time.time() - d['created'] > 1800 else labels[d['state']]) for d in docs) or '目前沒有共享資料。'
            reply += '\n' + HELP
        elif operation == 'revoke':
            target = read(c, app, actor, value)
            if target:
                if target['state'] != 'revoked':
                    target.update(state='revoked', version=target['version'] + 1, revoked=time.time())
                    save(c, app, actor, target)
                reply = '已撤銷共享 ' + value + '。後續任務回覆不再載入這份快照及使用它的舊回覆；尚未開始發送的生成結果會被攔住。已開始發送或已送達的頻道訊息及他人另行貼出的內容不會被刪除。'
            else:
                reply = '沒有找到你本人的這份共享記錄，未變更其他資料。'
        elif operation == 'confirm':
            target = read(c, app, actor, value)
            if not target or target['thread'] != body['thread']:
                reply = '請回到提出共享的對話，使用該次預覽的編號確認。'
            elif target['state'] != 'pending':
                reply = '這份共享已處理，不會再次啟用。可說「查看共享資料」查看記錄。'
            elif time.time() - target['created'] > 1800:
                reply = '預覽已過期，請重新提出共享並核對範圍。'
        elif operation == 'prepare':
            name, text = value
            if not text or len(text) > 3000 or SECRET.search(text):
                reply = '請選擇 3000 字以內的非敏感文字；不要包含密碼、金鑰或驗證碼。尚未共享。'
            else:
                cooperation_channel.migrate_records(app, c, actor)
                rows = c.execute('SELECT id,document FROM personal_task_records WHERE actor=?', (actor,)).fetchall()
                matches = []
                for row in rows:
                    record = app.unseal(actor, 'task:' + row['id'], row['document'])
                    channel = record['channel']
                    if channel.get('state') == 'created' and name in (channel.get('name'), row['id']):
                        matches.append((row['id'], channel))
                if len(matches) != 1:
                    reply = '沒有找到唯一的本人任務。請從任務總覽確認完整名稱；同名時請指定任務編號。尚未共享。'
                else:
                    task, channel = matches[0]
                    target = {'id': uuid.uuid4().hex[:12], 'task': task, 'room': channel['room_id'],
                              'name': channel.get('name', name), 'text': text, 'thread': body['thread'],
                              'turn': body['id'], 'created': time.time(), 'state': 'pending', 'version': 1}
        if reply is not None:
            return receipt(c, app, actor, body, reply)
    try:
        context = live_context(app, actor, target['room'])
        if context['task']['task_id'] != target['task']:
            raise ValueError('TASK_CHANGED')
    except Exception:
        reply = '暫時無法核對這個任務的權限、成員或狀態，尚未啟用共享。請確認任務有效且主 AI 已加入後重試。'
    with app.database() as c:
        a, replay = validate(c, app, actor, body)
        if replay:
            return app.snapshot(c, actor)
        if reply is None and operation == 'prepare':
            active = [read(c, app, actor, r['id']) for r in c.execute('SELECT id FROM personal_task_shares WHERE actor=? AND task=?', (actor, target['task'])).fetchall()]
            if sum(d['state'] == 'active' for d in active) >= 6 or sum(len(d['text']) for d in active if d['state'] == 'active') + len(target['text']) > 10000:
                reply = '每個任務最多 6 份、合計 10000 字共享資料，請先撤銷不再使用的資料。'
            else:
                target['name'] = next((e.get('content', {}).get('name', target['name']) for e in context['events'] if e.get('type') == 'm.room.name' and e.get('state_key') == ''), target['name'])
                target['scope'] = context['scope']
                save(c, app, actor, target)
                names={e.get('state_key'):e.get('content',{}).get('displayname','成員') for e in context['events'] if e.get('type')=='m.room.member'}
                members = '、'.join(names.get(member,'成員') for member in sorted(context['members']))
                reply = ('執行者：你的同一個主 AI。操作：向指定任務提供文字快照。此確認不呼叫模型、不啟動任務；後續使用資料的 AI 回覆仍計入模型用量。\n尚未共享。目標：' + target['name'] + '\n可見成員（含主 AI）：' + members +
                         '\n\n只提供以下文字快照：\n' + target['text'] +
                         '\n\n不包含其他私人聊天或記憶，原文變動不會自動同步。成員或任務範圍改變後停止提供，需重新確認；已發出的內容無法靠撤銷收回。\n若同意，請回覆「確認共享 ' + target['id'] + '」（30 分鐘內）。')
        elif reply is None:
            current = read(c, app, actor, target['id'])
            if current != target or context['scope'] != target['scope'] or time.time() - target['created'] > 1800:
                reply = '共享記錄、成員或任務範圍已改變，未啟用。請重新提出共享並確認。'
            else:
                rows = c.execute('SELECT id FROM personal_task_shares WHERE actor=? AND task=?', (actor, target['task'])).fetchall()
                active = [read(c, app, actor, r['id']) for r in rows]
                if sum(d['state'] == 'active' for d in active) >= 6 or sum(len(d['text']) for d in active if d['state'] == 'active') + len(target['text']) > 10000:
                    reply = '每個任務最多 6 份、合計 10000 字共享資料，請先撤銷不再使用的資料。'
                else:
                    target.update(state='active', version=2, confirmed=time.time())
                    save(c, app, actor, target)
                    reply = '已啟用共享 ' + target['id'] + '，僅供「' + target['name'] + '」原成員範圍使用。在任務頻道 @我說「查看共享資料」可看快照和來源；撤銷請在私人對話說「撤銷共享 ' + target['id'] + '」。'
        return receipt(c, app, actor, body, reply)


def channel_command(text, events, robot, shared):
    text = text.strip()
    name = next((e.get('content', {}).get('displayname', '') for e in events
                 if e.get('type') == 'm.room.member' and e.get('state_key') == robot), '')
    for prefix in (robot, '@' + name if name else '', name):
        if prefix and text.startswith(prefix):
            text = text[len(prefix):].lstrip(' :：,，\n')
    if text.strip(' 。！!') not in ('查看共享\u8d44料', '查看共享資料'):
        return None
    if not shared['items']:
        return '目前沒有在此任務及成員範圍內有效的共享資料。'
    return '\n\n'.join('【共享來源 ' + d['id'] + '】\n' + d['source'] + '\n' + d['text'] for d in shared['items'])


def source_footer(reply, shared):
    """Validate model citation IDs; list supplied sources without claiming actual use."""
    ids = {d['id'] for d in shared['items']}
    for identifier in re.findall(r'【共享[來\u6765]源\s+([^】]+)】', reply):
        if identifier.strip() not in ids:
            raise ValueError('INVALID_SHARE_CITATION')
    if not ids:
        return reply
    return reply + '\n\n本次可用共享來源：' + '、'.join(sorted(ids)) + '。可 @我說「查看共享資料」查看原文快照。'
