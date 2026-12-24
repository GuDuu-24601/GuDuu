# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Dedicated personal-AI Matrix listener. Run separately from the private chat API.

No old automation is resumed. Each request is explicitly addressed to a bound AI.
Unknown model outcomes are preserved and never automatically charged again.
"""
from guduu_personal.accounts import dispatch_policy
from guduu_personal.connectors import mcp_connections
from guduu_personal.connectors import connection_access
import asyncio
from guduu_personal.billing import task_budget
import hashlib
from guduu_personal.channel import cooperation
from guduu_personal.context import conversation_judgment
import task_routing
from guduu_personal.memory import task_memory
from guduu_personal.catalog import capability_reports
from guduu_personal.channel import channel_reports
from guduu_personal.goals import task_sharing
from guduu_personal.goals import task_lifecycle
from guduu_personal.channel import channel_autonomy
from guduu_personal.channel import channel_scope
from guduu_personal.prompts.prompt_suggestion import extract as extract_prompt_suggestion
from guduu_personal.goals.task_dispatch import dispatched_task
from guduu_personal.channel.channel_request import model_request_id
from guduu_personal.channel.channel_progress import ChannelProgress
from guduu_personal.channel.channel_process_outbox import ProcessOutbox, drain as drain_process_outbox, install as install_process_outbox
import json
import os
import time
from pathlib import Path
from urllib.parse import quote

from guduu_personal.accounts import personal_avatar
from guduu_personal.privacy import privacy_http as httpx
import app
from guduu_personal.channel.channel_identity import actor_for, credential, guard, explicit_mention, private_pair_message, install, registry, display_name
from guduu_personal.channel.channel_dialogue import generate, request_id, summarize_task


profile_checks = {}

def initialize():
    install(app)
    with app.database() as c:
        install_process_outbox(c)
        task_memory.install(c)
        task_sharing.install(c)
        task_lifecycle.install(c)
        channel_autonomy.install(c)
        c.execute("""CREATE TABLE IF NOT EXISTS personal_channel_replies (
            actor TEXT NOT NULL, room TEXT NOT NULL, event TEXT NOT NULL,
            status TEXT NOT NULL, document TEXT NOT NULL, created REAL NOT NULL,
            PRIMARY KEY(actor,room,event))""")
        c.execute("""CREATE TABLE IF NOT EXISTS personal_channel_sync (
            actor TEXT PRIMARY KEY, document TEXT NOT NULL)""")


def store(actor, room, event, status, doc):
    with app.database() as c:
        c.execute('UPDATE personal_channel_replies SET status=?,document=? WHERE actor=? AND room=? AND event=?',
                  (status, app.seal(actor, request_id(room, event), doc), actor, room, event))


def process(http, actor, owner, robot, room, incoming):
    with app.database() as c:
        binding = c.execute('SELECT document FROM personal_channel_bindings WHERE actor=? AND room=?',
                            (actor, room)).fetchone()
        if not binding:
            return
        binding = app.unseal(actor, 'channel:' + room, binding['document'])
    if binding.get('state') != 'joined' or binding.get('user_id') != robot or binding.get('owner') != owner:
        return
    if not dispatch_policy.permits(app, 'channel_replies'):
        return  # Channel replies require the real usage ledger, never an unmetered fallback.
    identifier = incoming.get('event_id')
    if type(identifier) is not str or not identifier.startswith('$'):
        return
    events = guard(app, http, room, owner, robot)
    audience_scope = channel_scope.epoch(room, events)
    # Re-fetch the canonical event; never trust caller-provided text or sender.
    event_response = http.get(app.MATRIX + '/_matrix/client/v3/rooms/' + quote(room, safe='') +
                              '/event/' + quote(identifier, safe=''))
    event_response.raise_for_status()
    event = event_response.json()
    if event.get('event_id') != identifier:
        return
    if event.get('content', {}).get('co.guduu.terminal_report.v1'):
        return  # A terminal receipt is a report, never an autonomous task trigger.
    if event.get('sender') in {r.get('user_id') for r in registry()}:
        return  # Never let one personal AI trigger another.
    ts = event.get('origin_server_ts')
    if type(ts) not in (int, float) or not 0 <= time.time() * 1000 - ts <= 120000:
        return
    channel_scope.require_same(room, guard(app, http, room, owner, robot), audience_scope)
    if not any(e.get('type') == 'm.room.member' and e.get('state_key') == event.get('sender') and
               e.get('content', {}).get('membership') == 'join' for e in events):
        return
    # Reserve simulation commands only for the designated sandbox owner.
    # A disabled simulation must never turn a retry into an ordinary paid turn.
    natural = False
    if (actor == os.environ.get("PERSONAL_STRIPE_SANDBOX_ACTORS")
            and event.get("sender") == owner):
        from channel_delivery import chat
        natural = chat.recognizes(event)
    if event.get('type') == 'co.guduu.sandbox.goal.v1' or natural:
        from channel_delivery import handle
        members = {e.get('state_key') for e in events if e.get('type')=='m.room.member'
                   and e.get('content',{}).get('membership') in ('join','invite')}
        if members != {owner,robot} or event.get('room_id') != room:
            return
        def recheck():
            channel_scope.require_same(room,guard(app,http,room,owner,robot),audience_scope)
            current=http.get(app.MATRIX+'/_matrix/client/v3/rooms/'+quote(room,safe='')+'/event/'+quote(identifier,safe=''))
            current.raise_for_status()
            if current.json()!=event:
                if any(current.json().get(k)!=event.get(k) for k in ('content','sender','room_id','type','event_id')):
                    raise ValueError('SOURCE_CHANGED')
        if natural:
            return chat.handle(app,http,actor,owner,robot,room,event,audience_scope,recheck)
        return handle(app,actor,owner,robot,room,event,audience_scope,recheck)
    if dispatched_task(event, owner, robot):
        with app.database() as c:
            if not app.account(c,actor).get('enabled'):return
        try:
            http.post(app.MATRIX + '/_matrix/client/v3/rooms/' + quote(room,safe='') +
                '/receipt/m.read/' + quote(identifier,safe=''), json={}, timeout=3).raise_for_status()
        except Exception:
            pass
        return  # Received by this identity; execution remains separately authenticated.
    implicit_pair = private_pair_message(event, events, owner, robot)
    automatic=not (explicit_mention(event,robot) or implicit_pair)
    participation=channel_autonomy.authorized(app,actor,events,owner,robot) if automatic else None
    if automatic:
        if not channel_autonomy.eligible(event,participation):return
        # Apply the same bounded text and credential exclusions as task sources before dispatch.
        source=task_memory.canonical(app,http,room,identifier)
        if source['text']!=event['content']['body']:return
    try:task_context=cooperation.room_task(events)
    except (ValueError,TypeError):return
    lifecycle=task_lifecycle.read(app,actor,task_context['task_id']) if task_context else None
    started=time.time()
    task_digest=hashlib.sha256(json.dumps(task_context,sort_keys=True,ensure_ascii=False).encode()).hexdigest()
    memory_context=task_memory.context(app,http,actor,owner,robot,room) if task_context else None
    summary=task_memory.recall(app,http,actor,owner,robot,room,identifier,event['content']['body']) if memory_context else None
    with app.database() as c:
        shared = task_sharing.material(c, app, actor, memory_context, room)
        connections = connection_access.channel_scope(app.account(c,actor),memory_context,room)
    doc = {'connection_epoch': connections['epoch'], 'implicit_pair': implicit_pair, 'channel_scope': audience_scope, 'share_epoch': shared['epoch'], 'automatic':automatic,'auto_scope':participation['scope'] if participation else None,'memory_scope':memory_context['scope'] if memory_context else None, 'text': event['content']['body'], 'sender': event['sender'], 'task_context_digest':task_digest}
    history = []
    with app.database() as c:
        if c.execute('SELECT 1 FROM personal_channel_replies WHERE actor=? AND room=? AND event=?',
                     (actor, room, identifier)).fetchone():
            return
        account=app.account(c,actor)
        if not account.get('enabled'):return
        if automatic and not channel_autonomy.reserve(c,actor,room,identifier):return
        # The receipt is committed BEFORE dispatch. Unknown replies must not be replayed.
        c.execute('INSERT INTO personal_channel_replies VALUES (?,?,?,?,?,?)',
                  (actor, room, identifier, 'pending', app.seal(actor, request_id(room, identifier), doc), time.time()))
        member_since = next((e.get('origin_server_ts', time.time() * 1000) / 1000 for e in events
            if e.get('type') == 'm.room.member' and e.get('state_key') == event.get('sender')), time.time())
        previous = c.execute("""SELECT event,document FROM personal_channel_replies
            WHERE actor=? AND room=? AND status='sent' AND created>=? ORDER BY created DESC LIMIT 10""", (actor, room, member_since)).fetchall()
        account = app.account(c, actor)
    def current_status():
        with app.database() as c:
            row = c.execute('SELECT status FROM personal_channel_replies WHERE actor=? AND room=? AND event=?', (actor,room,identifier)).fetchone()
            return row['status'] if row else 'unknown'
    from contextlib import nullcontext
    indicator = ChannelProgress(http, app.MATRIX, room, robot, identifier, request_id(room, identifier),
        lambda: channel_scope.require_same(room, guard(app,http,room,owner,robot), audience_scope), current_status,
        outbox=ProcessOutbox(app, actor, room, identifier, request_id(room, identifier), robot, audience_scope))
    if automatic: indicator.record('processing', summary='已收到本次頻道請求。', sources=[dict(title='觸發本次回覆的頻道消息', event=identifier)])
    with (nullcontext(indicator) if automatic else indicator) as progress:
        for row in reversed(previous):
            prior = app.unseal(actor, request_id(room, row['event']), row['document'])
            if prior.get('channel_scope') != audience_scope:continue
            if prior.get('task_context_digest') != task_digest and (task_context is not None or prior.get('task_context_digest')):continue
            if prior.get('share_epoch') != shared['epoch']:continue
            if prior.get('connection_epoch') != connections['epoch']:continue
            if automatic and prior.get('auto_scope')!=participation['scope']:continue
            if memory_context:
                if prior.get('memory_scope') != memory_context['scope']:continue
                try:
                    with app.database() as c:
                        source=c.execute('SELECT 1 FROM personal_task_memory_events WHERE actor=? AND task=? AND scope=? AND event=?',(actor,task_context['task_id'],memory_context['scope'],row['event'])).fetchone()
                    if not source:continue
                    original=task_memory.canonical(app,http,room,row['event'])
                    if original['text']!=prior['text']:continue
                    receipt=http.get(app.MATRIX+'/_matrix/client/v3/rooms/'+quote(room,safe='')+'/event/'+quote(prior.get('reply_revision_event') or prior['reply_event'],safe=''),timeout=3)
                    receipt.raise_for_status()
                    saved_content=receipt.json().get('content',{})
                    if (saved_content.get('m.new_content',{}) if prior.get('reply_revision_event') else saved_content).get('body')!=prior['reply']:continue
                except Exception:continue
            history.extend([{'role': 'user', 'content': prior['text']},
                            {'role': 'assistant', 'content': prior['reply']}])
        try:
            channel_scope.require_same(room, guard(app, http, room, owner, robot), audience_scope)
            if cooperation.room_task(guard(app, http, room, owner, robot)) != task_context:raise ValueError('TASK_CHANGED')
            if automatic and channel_autonomy.authorized(app,actor,guard(app,http,room,owner,robot),owner,robot)!=participation:raise ValueError('AUTO_DISABLED')
            with app.database() as c:
                account=app.account(c,actor)
                if not account.get('enabled'):raise ValueError('ACCOUNT_DISABLED')
            with app.database() as c:
                if task_sharing.material(c,app,actor,memory_context,room) != shared:raise ValueError('SHARING_CHANGED')
            progress.record('context_ready', summary='已複核頻道權限並整理本次可用上下文；未公開私人上下文內容。')
            reply = None if automatic else task_sharing.channel_command(doc['text'], events, robot, shared)
            source_lookup = reply is not None
            report=None
            report_kind=None if automatic or reply is not None else channel_reports.request(doc['text'],events,robot)
            if report_kind:
                if not account.get('skill_enabled',{}).get(report_kind,True):reply='這項能力已停用。';source_lookup=True
                elif report_kind=='chief-of-staff':reply='跨任務彙總請在主 AI 私聊中提出；這裡不讀取其他頻道的任務。';source_lookup=True
                else:
                    report=channel_reports.collect(app,http,room,events,robot,doc['text'],report_kind)
                    progress.record('report_read', summary='已查找本頻道報告資料，共 %d 條可用文字消息。' % len(report['records']),
                        sources=[dict(title='本頻道報告來源消息', event=v['event']) for v in report['records']][:20])
                    if not report['sources']:reply='指定期間沒有可用的文字來源。只讀取目前成員加入後的最近可見訊息；請提供文字資料或縮小範圍。';source_lookup=True
            connection_material=None
            mcp_context=None
            if reply is None and not automatic and not report and doc['sender']==owner:
                mcp_context=mcp_connections.documentation(account,doc['text'])
                if connections['repositories']:
                    connection_access.github.renew(app,actor)
                    with app.database() as c:account=app.account(c,actor)
                    if connection_access.channel_scope(account,memory_context,room)!=connections:raise ValueError('CONNECTION_CHANGED')
                connection_material=connection_access.read_material(account,doc['text'],allowed=connections['repositories'])
                channel_scope.require_same(room,guard(app,http,room,owner,robot),audience_scope)
                with app.database() as c:
                    if connection_access.channel_scope(app.account(c,actor),memory_context,room)!=connections:raise ValueError('CONNECTION_CHANGED')
            if reply is None:
                purpose = 'channel-auto' if automatic else 'channel-mention'
                judgment=None
                if not automatic and not report:
                    selection_settings=app.model_settings(actor,account,
                        model_request_id(actor,'skill_selection',request_id(room,identifier)),
                        task=request_id(room,identifier),purpose='skill_selection')
                    try:judgment=conversation_judgment.choose(selection_settings,doc['text'],history,channel=True,previous=task_context)
                    finally:selection_settings.clear()
                    # Recheck the audience after the additional network round trip.
                    channel_scope.require_same(room,guard(app,http,room,owner,robot),audience_scope)
                    if cooperation.room_task(guard(app,http,room,owner,robot))!=task_context:raise ValueError('TASK_CHANGED')
                    with app.database() as c:
                        latest=app.account(c,actor)
                        if not latest.get('enabled') or latest['revision']!=account['revision']:raise ValueError('ACCOUNT_CHANGED')
                        if task_sharing.material(c,app,actor,memory_context,room)!=shared:raise ValueError('SHARING_CHANGED')
                    if task_context and task_lifecycle.read(app,actor,task_context['task_id'])!=lifecycle:raise ValueError('TASK_CHANGED')
                    doc['conversation_judgment']=judgment
                with task_routing.judgment_scope((judgment or conversation_judgment.unavailable()) if not automatic and not report else None):
                    settings = app.model_settings(actor, account, model_request_id(actor, purpose, request_id(room, identifier)),
                        task=request_id(room, identifier), purpose=purpose, text=doc['text'], channel_dialogue=not automatic and not report)
                    details = dict(summary='已準備模型請求，開始生成本次答覆。', model=settings.get('_selection', {}).get('actual_model') or settings['model'])
                    if not automatic: progress.emit('generating', **details)
                    else: progress.record('generating', **details)
                    _shadow_start = time.monotonic()
                    try:
                        reply = asyncio.run(generate(settings, account.get('name', 'GuDuu'), history, doc['text'],task_context=task_context,task_memory=summary,automatic=automatic,task_lifecycle=lifecycle,shared_material=shared['items'],report=report,connection_material=connection_material,mcp_context=mcp_context))
                    finally:
                        try:
                            if not automatic and not report and doc['sender']==owner and judgment:
                                from channel_shadow import capture
                                capture(doc, settings, actor, request_id(room,identifier),
                                        time.monotonic()-_shadow_start,
                                        manual=account.get('selection','auto')!='auto',
                                        special=bool(connection_material or mcp_context or shared['items']
                                                     or summary or task_context))
                        except Exception:
                            pass
                if report:
                    channel_reports.recheck(app,http,report)
                    reply+='\n\n範圍：最近 '+str(report['days'])+' 天、目前成員加入後，最多最近 40 則中的 20 則可用文字訊息。附件與更早紀錄不在本次範圍。'
                    doc['report_sources']=[{'event':v['event'],'digest':v['digest']} for v in report['records']]
            if automatic:
                reply=channel_autonomy.reply(reply)
                if reply is None:
                    store(actor,room,identifier,'quiet',doc);progress.record('quiet', outcome='本次決定不發送回覆。');return
            if not automatic and not source_lookup and isinstance(reply, str):
                reply, _, _ = extract_prompt_suggestion(reply)
            if type(reply) is not str or not reply.strip() or len(reply) > 16000:
                raise ValueError('INVALID_REPLY')
            if not source_lookup:
                reply = task_sharing.source_footer(reply, shared)
            progress.record('generated', summary='已取得答覆文本並檢查長度；尚未確認發送。')
            doc['reply'] = reply
            store(actor, room, identifier, 'generated', doc)
        except Exception:
            store(actor, room, identifier, 'unknown', doc)
            if automatic:progress.record('failed', outcome='本次處理未確認完成，請核對主聊天；不自動重試。');return  # Quiet failure, no automatic retry or error spam.
            try:
                if task_context:
                    task_lifecycle.reconcile(app,http,actor,owner,robot,room,started)
                    if task_lifecycle.read(app,actor,task_context['task_id'])!=lifecycle:return
                channel_scope.require_same(room, guard(app, http, room, owner, robot), audience_scope)
                http.put(app.MATRIX + '/_matrix/client/v3/rooms/' + quote(room, safe='') +
                         '/send/m.room.message/' + request_id(room, identifier) + '-error',
                         json={'msgtype':'m.notice', 'body':'這次暫時無法回覆，請稍後重新 @我。此請求不會自動重試。',
                               'm.mentions':{'user_ids':[]},
                               'm.relates_to':{'m.in_reply_to':{'event_id':identifier}}}).raise_for_status()
            except Exception:
                pass
            return
        # Membership and task state may have changed while the model was running.
        try:
            progress.record('checking', summary='複核發送權限、頻道狀態和本次上下文。')
            if task_context:
                task_lifecycle.reconcile(app,http,actor,owner,robot,room,started)
                if task_lifecycle.read(app,actor,task_context['task_id'])!=lifecycle:raise ValueError('TASK_LIFECYCLE_CHANGED')
            if cooperation.room_task(guard(app, http, room, owner, robot)) != task_context:raise ValueError('TASK_CHANGED')
            if memory_context:
                current_memory_context=task_memory.context(app,http,actor,owner,robot,room)
                if not current_memory_context or current_memory_context['scope']!=memory_context['scope']:raise ValueError('MEMORY_SCOPE_CHANGED')
                if task_memory.recall(app,http,actor,owner,robot,room,identifier,event['content']['body'])!=summary:raise ValueError('MEMORY_CHANGED')
            if automatic:
                if channel_autonomy.authorized(app,actor,guard(app,http,room,owner,robot),owner,robot)!=participation:raise ValueError('AUTO_DISABLED')
                latest=task_memory.canonical(app,http,room,identifier)
                if latest['text']!=doc['text']:raise ValueError('SOURCE_CHANGED')
                with app.database() as c:
                    if not app.account(c,actor).get('enabled'):raise ValueError('ACCOUNT_DISABLED')
            channel_scope.require_same(room, guard(app, http, room, owner, robot), audience_scope)
            if report:channel_reports.recheck(app,http,report)
            connection_access.recheck_material(account,connection_material)
            with app.database() as c:
                if report_kind and not app.account(c,actor).get('skill_enabled',{}).get(report_kind,True):raise ValueError('REPORT_DISABLED')
                if not app.account(c,actor).get('enabled'):raise ValueError('ACCOUNT_DISABLED')
            content = {'msgtype': 'm.notice', 'body': reply, 'm.mentions': {'user_ids': []},
                       'co.guduu.ai_process': {'version': 1, 'source': identifier, 'run': request_id(room, identifier)},
                       'm.relates_to': {'m.in_reply_to': {'event_id': identifier}}}
            # Revoke and the final send share a single writer lock. Once revoke commits,
            # no already-generated result with the former grant can begin delivery.
            progress.record('delivering', summary='正在發送與本次請求關聯的答覆。')
            with app.database() as c:
                if task_sharing.material(c,app,actor,memory_context,room) != shared:raise ValueError('SHARING_CHANGED')
                if connection_access.channel_scope(app.account(c,actor),memory_context,room)!=connections:raise ValueError('CONNECTION_CHANGED')
                result = http.put(app.MATRIX + '/_matrix/client/v3/rooms/' + quote(room, safe='') +
                                  '/send/m.room.message/' + request_id(room, identifier), json=content, timeout=5)
                result.raise_for_status()
                doc['reply_event'] = result.json()['event_id']
            store(actor, room, identifier, 'sent', doc)
            progress.record('done', outcome='答覆已發送並保存。')
        except Exception as exc:
            discarded = isinstance(exc, ValueError) and str(exc) in ('CONNECTION_CHANGED', 'REPORT_DISABLED', 'REPORT_SOURCE_CHANGED', 'CHANNEL_SCOPE_CHANGED', 'CHANNEL_SCOPE_UNAVAILABLE', 'SHARING_CHANGED', 'MEMORY_SCOPE_CHANGED', 'MEMORY_CHANGED', 'TASK_CHANGED', 'TASK_LIFECYCLE_CHANGED')
            store(actor, room, identifier, 'discarded' if discarded else 'delivery_unknown', doc)
            progress.record('failed', outcome='本次處理未確認完成，請核對主聊天；不自動重試。')


def poll(owner):
    actor = actor_for(app, owner)
    row = credential(app, actor, owner)
    with httpx.Client(timeout=35, trust_env=False, follow_redirects=False,
                      headers={'Authorization': 'Bearer ' + row['access_token']}) as http:
        who = http.get(app.MATRIX + '/_matrix/client/v3/account/whoami')
        who.raise_for_status()
        if who.json().get('user_id') != row['user_id']:
            raise ValueError('IDENTITY_CHANGED')
        # Retry saved UI metadata only, even when no new messages arrive.
        try:
            drain_process_outbox(app, http, actor, owner, row['user_id'], guard)
        except Exception:
            pass
        with app.database() as c:
            saved = c.execute('SELECT document FROM personal_channel_sync WHERE actor=?', (actor,)).fetchone()
            since = app.unseal(actor, 'channel-sync', saved['document'])['since'] if saved else None
        params = {'timeout': 0, 'filter': json.dumps({'room': {'timeline': {'limit': 30}}})}
        if since:
            params['since'] = since
        response = http.get(app.MATRIX + '/_matrix/client/v3/sync', params=params)
        response.raise_for_status()
        value = response.json()
        token = value['next_batch']
        if type(token) is not str or len(token) > 8192:
            raise ValueError('INVALID_SYNC')
        # Reconcile public names even when no message/sync event occurs after settings save.
        if time.monotonic() - profile_checks.get(actor, 0) >= 30:
            profile_checks[actor] = time.monotonic()
            try:
                personal_avatar.sync(app, actor, row, http)
            except Exception:
                pass  # Retry on the next profile sync; avatar failures must not stop dialogue.
            with app.database() as c:
                name = app.account(c, actor).get('name', 'GuDuu')
            profile = http.get(app.MATRIX + '/_matrix/client/v3/profile/' + quote(owner, safe='') + '/displayname')
            profile.raise_for_status()
            nickname = profile.json().get('displayname') or owner.split(':')[0].lstrip('@')
            wanted = (name or 'GuDuu')[:32] + '（' + str(nickname)[:64] + '的 AI 分身）'
            current = http.get(app.MATRIX + '/_matrix/client/v3/profile/' + quote(row['user_id'], safe='') + '/displayname')
            current.raise_for_status()
            if current.json().get('displayname') != wanted:
                http.put(app.MATRIX + '/_matrix/client/v3/profile/' + quote(row['user_id'], safe='') + '/displayname', json={'displayname': wanted}).raise_for_status()
        if since:
            for room, data in value.get('rooms', {}).get('join', {}).items():
                changes = data.get('state', {}).get('events', []) + data.get('timeline', {}).get('events', [])
                if any(e.get('type') == 'm.room.encryption' or (e.get('type') == 'm.room.member' and e.get('state_key') == owner and e.get('content', {}).get('membership') != 'join') for e in changes):
                    http.post(app.MATRIX + '/_matrix/client/v3/rooms/' + quote(room, safe='') + '/leave', json={}).raise_for_status()
                    continue
                controls=set()
                for event in data.get('timeline', {}).get('events', []):
                    try:
                        if task_lifecycle.handle(app,http,actor,owner,row['user_id'],room,event):controls.add(event.get('event_id'))
                    except Exception:
                        controls.add(event.get('event_id'))
                for event in data.get('timeline', {}).get('events', []):
                    if event.get('event_id') in controls:continue
                    try:
                        task_memory.capture(app,http,actor,owner,row['user_id'],room,event)
                    except Exception:
                        pass  # Unavailable evidence is never replaced by cached text.
                    try:
                        process(http, actor, owner, row['user_id'], room, event)
                    except Exception:
                        # No raw provider output, tokens or channel text in process logs.
                        continue
        with app.database() as c:
            c.execute('INSERT OR REPLACE INTO personal_channel_sync VALUES (?,?)',
                      (actor, app.seal(actor, 'channel-sync', {'since': token})))
        # First sync only establishes a cursor; never answer or summarize old history on startup.
        if since:
            # Upkeep is silent and bounded, separate from message-triggered replies.
            for pending_room in task_memory.due_rooms(app,actor):
                try:
                    task_memory.upkeep(app,http,actor,owner,row['user_id'],pending_room,summarize_task)
                except Exception:
                    continue


if __name__ == '__main__':
    from guduu_personal.channel.listener_shutdown import serve

    path = os.environ.get('PERSONAL_CHANNEL_IDENTITIES')
    if not path:
        raise SystemExit('Personal channel identities are not configured')
    serve(initialize, lambda: json.loads(Path(path).read_text())['identities'], poll)
