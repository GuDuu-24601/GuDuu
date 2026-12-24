# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Owner-only Matrix reminders using existing Sygnal/APNs pushers."""
import hashlib
import json
import time
import uuid
from datetime import datetime
from zoneinfo import ZoneInfo
from urllib.parse import quote
from guduu_personal.privacy import privacy_http as httpx
from guduu_personal.goals import goal_operations
from guduu_personal.goals import goal_followup
from guduu_personal.execution import execution_trace as _trace


def install(c):
    c.execute('CREATE TABLE IF NOT EXISTS personal_goal_delivery(actor TEXT PRIMARY KEY,revision TEXT,document TEXT)')
    c.execute('CREATE TABLE IF NOT EXISTS personal_goal_outbox(actor TEXT,id TEXT,state TEXT,created REAL,document TEXT,PRIMARY KEY(actor,id))')
    if 'attempted' not in {r[1] for r in c.execute('PRAGMA table_info(personal_goal_outbox)')}:
        c.execute('ALTER TABLE personal_goal_outbox ADD COLUMN attempted REAL NOT NULL DEFAULT 0')
    columns={r[1] for r in c.execute('PRAGMA table_info(personal_goal_outbox)')}
    for name,definition in [('attempts','INTEGER NOT NULL DEFAULT 0'),('retry_at','REAL NOT NULL DEFAULT 0'),('error_code',"TEXT NOT NULL DEFAULT ''"),('event_id',"TEXT NOT NULL DEFAULT ''")]:
        if name not in columns:c.execute('ALTER TABLE personal_goal_outbox ADD COLUMN '+name+' '+definition)



def settings(app,c,actor):
    row=c.execute('SELECT * FROM personal_goal_delivery WHERE actor=?',(actor,)).fetchone()
    return {'revision':row['revision'],**app.unseal(actor,'goal-delivery',row['document'])} if row else {'revision':'','enabled':False,'room':'','language':'en'}


def configure(app,actor,body):
    if set(body)!={'action','revision','enabled','room','language'} or type(body['enabled']) is not bool or type(body['room']) is not str or len(body['room'])>255 or body['language'] not in ('en','zh-Hant','ja','ko'):raise app.Rejected('INVALID_REQUEST')
    epoch=''
    if body['enabled']:
        try:_,epoch=goal_operations.private_room(app,actor,body['room'])
        except Exception:raise app.Rejected('PRIVATE_PAIR_REQUIRED',409) from None
    with app.database() as c:
        old=settings(app,c,actor)
        if old['revision']!=body['revision']:raise app.Rejected('CHANGED',409)
        value={k:body[k] for k in ('enabled','room','language')};value['epoch']=epoch
        c.execute('INSERT OR REPLACE INTO personal_goal_delivery VALUES(?,?,?)',(actor,str(uuid.uuid4()),app.seal(actor,'goal-delivery',value)))
        if app.identify()!=actor:raise app.Rejected('LOGIN_REQUIRED',401)
        return {'goal_delivery':settings(app,c,actor)}


def enqueue(app,c,actor,key,kind,goal=None,text=None,routine=None):
    from guduu_personal.catalog import launch_policy
    if goal and launch_policy.policy() is not None:
        from guduu_personal.goals import goal_automation
        _, record = goal_automation.load(app,c,actor,goal)
        if record and launch_policy.goal_blocked(record['goal']):return
    if kind=='saved_message' and not launch_policy.allowed('connectors','slack'):return
    config=settings(app,c,actor)
    if not config['enabled']:return
    ident=hashlib.sha256((actor+':'+key).encode()).hexdigest()
    if c.execute('SELECT 1 FROM personal_goal_outbox WHERE actor=? AND id=?',(actor,ident)).fetchone():return
    if kind=='daily':
        # One fresh daily summary, never a burst of stale daily reminders.
        for row in c.execute("SELECT id,document FROM personal_goal_outbox WHERE actor=? AND state='queued'",(actor,)).fetchall():
            if app.unseal(actor,'goal-notice:'+row['id'],row['document'])['kind']=='daily':c.execute('UPDATE personal_goal_outbox SET state=? WHERE actor=? AND id=?',('superseded',actor,row['id']))
    texts={'en':'Your GuDuu goals have an update. Open Goals to review progress or the next action.','zh-Hant':'你的 GuDuu 目標有新進展。請開啟「目標」查看結果或下一步。','ja':'GuDuu の目標に更新があります。「目標」で結果や次の手順を確認してください。','ko':'GuDuu 목표가 업데이트되었습니다. 목표에서 결과와 다음 단계를 확인하세요.'}
    value=dict(revision=config['revision'],room=config['room'],epoch=config['epoch'],kind=kind,goal=goal,text=texts[config['language']])
    if kind=='completed':
        value['completion_key']=key
    if kind=='routine':
        # Owner-approved routine output; the stored result remains the authority.
        if type(text) is not str or not text.strip() or type(routine) is not str:return
        value.update(text=text,routine=routine)
    if kind=='saved_message':
        binding=c.execute('SELECT generation FROM personal_event_subscriptions WHERE actor=?',(actor,)).fetchone()
        if not binding:return
        value['event_generation']=binding[0]
        value['event_preferences']=goal_followup.settings(app,c,actor)['revision']
        value['text']={'en':'You saved a message in Slack.','zh-Hant':'你在 Slack 儲存了一則訊息。','ja':'Slack でメッセージを保存しました。','ko':'Slack에서 메시지를 저장했습니다.'}[config['language']]
    c.execute('INSERT OR IGNORE INTO personal_goal_outbox(actor,id,state,created,document) VALUES(?,?,?,?,?)',(actor,ident,'queued',time.time(),app.seal(actor,'goal-notice:'+ident,value)))


def eligible(app,c,actor,value,now):
    """Recheck current consent and goal state immediately before delivery."""
    from guduu_personal.goals import idea_board
    config=settings(app,c,actor);schedule=goal_followup.settings(app,c,actor)
    if not app.account(c,actor).get('enabled') or not config['enabled'] or config['revision']!=value['revision']:
        return 'cancelled'
    from guduu_personal.catalog import launch_policy
    if value['kind']=='saved_message' and not launch_policy.allowed('connectors','slack'):return 'cancelled'
    if value['kind']=='saved_message':
        from guduu_personal.connectors import slack_connection
        policy=schedule.get('saved_message_notices',{})
        binding=c.execute('SELECT generation FROM personal_event_subscriptions WHERE actor=?',(actor,)).fetchone()
        if (not binding or schedule['revision']!=value.get('event_preferences') or not policy.get('enabled') or now<policy['paused_until']
                or binding[0]!=value.get('event_generation') or slack_connection.binding(app.account(c,actor))!=binding[0]):
            return 'cancelled'
    if value['kind']=='routine':
        from guduu_personal.goals import routines
        if not routines.deliverable(app,c,actor,value.get('routine')):return 'cancelled'
    if value.get('goal'):
        row=c.execute('SELECT document FROM personal_ideas WHERE actor=? AND id=?',(actor,value['goal'])).fetchone()
        goal=(app.unseal(actor,idea_board.KIND+value['goal'],row['document']).get('goal') or {}) if row else {}
        if launch_policy.goal_blocked(goal):return 'cancelled'
        if value['kind']=='completed':
            from guduu_personal.goals import goal_automation as flow
            grant, approved=flow.grant(app,c,actor,value['goal'])
            evidence=goal.get('completion_evidence') or {}
            if (goal.get('status')!='completed' or not grant or grant['enabled']
                    or value.get('completion_key')!=grant['id']+':done'
                    or not flow.source_available(c,actor,goal)
                    or evidence.get('source')!='approved_plan_receipts'
                    or evidence.get('grant')!=grant['id'] or evidence.get('plan')!=approved['plan']
                    or flow.fingerprint(goal)!=approved['plan']):
                return 'cancelled'
            try:
                steps=flow.guard.verify(flow.TransactionHost(app,c),c,actor,value['goal'],goal,grant['id'],approved)
            except ValueError:
                return 'cancelled'
            if evidence.get('steps')!=steps:return 'cancelled'
        if goal.get('status') not in ('active','blocked','planned') and not (goal.get('status')=='completed' and value['kind']=='completed'):
            return 'cancelled'
        if goal.get('status')!='completed' and goal.get('followup_enabled',True) is False:return 'cancelled'
    if value['kind']=='daily':
        active=any((g:=app.unseal(actor,idea_board.KIND+r['id'],r['document']).get('goal') or {}).get('status') in ('planned','active','blocked') and g.get('followup_enabled',True) is not False and not launch_policy.goal_blocked(g) for r in c.execute('SELECT * FROM personal_ideas WHERE actor=?',(actor,)))
        if not schedule['enabled'] or not active:return 'cancelled'
    hour=datetime.fromtimestamp(now,ZoneInfo(schedule['timezone'])).hour
    from guduu_personal.goals import goal_cadence
    # The owner's validated quiet hours apply; DEFAULT_SETTINGS covers owners
    # who have not configured them.
    return 'quiet' if goal_cadence.chat_busy(c,actor,now) or goal_followup.quiet(hour,schedule['quiet_start'],schedule['quiet_end']) else 'ready'


def pending_rows(app,now):
    # Selection is a stable read snapshot. Eligibility and delivery claims below
    # still use writer transactions; a read snapshot never authorizes delivery.
    with app.database(readonly=True) as c:
        return c.execute("SELECT * FROM personal_goal_outbox WHERE state IN ('queued','sending') AND retry_at<=? ORDER BY attempted,created LIMIT 20",(now,)).fetchall()


def tick(app,now=None):
    now=time.time() if now is None else now;sent=0
    rows=pending_rows(app,now)
    for row in rows:
        actor=row['actor'];ident=row['id'];value=app.unseal(actor,'goal-notice:'+ident,row['document'])
        with app.database() as c:
            c.execute('UPDATE personal_goal_outbox SET attempted=? WHERE actor=? AND id=?',(now,actor,ident))
            permission=eligible(app,c,actor,value,now)
            if permission=='cancelled':
                c.execute("UPDATE personal_goal_outbox SET state='cancelled' WHERE actor=? AND id=?",(actor,ident));continue
            if permission=='quiet':continue
            if value['kind']=='daily' and 'brief' not in value:
                # Compose once, at the first ready attempt, so the brief reflects the
                # goals at delivery time and every retry sends identical content.
                from guduu_personal.goals import goal_brief
                brief=goal_brief.compose(app,c,actor,now)
                if brief is None:
                    c.execute("UPDATE personal_goal_outbox SET state='cancelled' WHERE actor=? AND id=?",(actor,ident));continue
                value={**value,'brief':brief,'text':goal_brief.render(brief,settings(app,c,actor)['language'])}
                c.execute('UPDATE personal_goal_outbox SET document=? WHERE actor=? AND id=?',(app.seal(actor,'goal-notice:'+ident,value),actor,ident))
            c.execute("UPDATE personal_goal_outbox SET state='sending',attempts=attempts+1 WHERE actor=? AND id=? AND state IN ('queued','sending')",(actor,ident))
        try:
            identity,epoch=goal_operations.private_room(app,actor,value['room'])
            if epoch!=value['epoch']:raise ValueError('MEMBERSHIP_CHANGED')
            with app.database() as c:
                permission=eligible(app,c,actor,value,now)
                if permission!='ready':
                    if permission=='cancelled':c.execute("UPDATE personal_goal_outbox SET state='cancelled' WHERE actor=? AND id=?",(actor,ident))
                    continue
            from guduu_personal.goals import goal_matrix_transport
            marker={'id':ident,'kind':value['kind']}
            if value.get('brief'):marker['brief']={'version':value['brief']['version'],'day':value['brief']['day'],'counts':value['brief']['counts']}
            notice={'msgtype':'m.text','body':value['text'],'m.mentions':{'user_ids':[identity['owner']]},'co.guduu.goal_reminder.v1':marker}
            with goal_matrix_transport.operation(identity,value['room'],transaction=ident,notice=notice), httpx.Client(timeout=8,trust_env=False,follow_redirects=False,headers={'Authorization':'Bearer '+identity['access_token']}) as http:
                response=http.put(app.MATRIX+'/_matrix/client/v3/rooms/'+quote(value['room'],safe='')+'/send/m.room.message/goal-'+ident,json=notice)
                response.raise_for_status()
                event_id=response.json().get('event_id')
                if type(event_id) is not str or not event_id.startswith('$') or len(event_id)>255:raise ValueError('DELIVERY_UNKNOWN')
            with app.database() as c:c.execute("UPDATE personal_goal_outbox SET state='sent',event_id=?,error_code='',retry_at=0 WHERE actor=? AND id=?",(event_id,actor,ident))
            sent+=1
        except Exception as error:
            # Fixed classifications only: never persist provider bodies, tokens or URLs.
            code='delivery_unconfirmed'
            if isinstance(error,httpx.TimeoutException):code='network_timeout'
            elif isinstance(error,httpx.HTTPStatusError):
                code='authorization_required' if error.response.status_code in (401,403) else 'rate_limited' if error.response.status_code==429 else 'service_unavailable'
            elif isinstance(error,ValueError) and str(error) in ('MEMBERSHIP_CHANGED','PREFERENCE_CHANGED'):
                code='connection_changed'
            delay=min(3600,60*2**min(row['attempts'],6))
            with app.database() as c:
                c.execute("UPDATE personal_goal_outbox SET error_code=?,retry_at=? WHERE actor=? AND id=? AND state='sending'",(code,now+delay,actor,ident))
            # Only the stable Matrix PUT may retry. Never replay goal execution.
            continue
    return sent


def projection(c,actor):
    counts={r['state']:r['n'] for r in c.execute('SELECT state,COUNT(*) AS n FROM personal_goal_outbox WHERE actor=? GROUP BY state',(actor,))}
    rows=c.execute('SELECT id,state,attempted,attempts,retry_at,error_code,event_id FROM personal_goal_outbox WHERE actor=? ORDER BY created DESC,id LIMIT 10',(actor,)).fetchall()
    return {'counts':counts,'recent':[dict(r) for r in rows],'phone_delivery':'not_verified','receipt_meaning':'Matrix event accepted, not proof of phone delivery'}


@_trace.timed("notification_status")
def runtime_status(app,c,actor):
    import goal_worker_health
    value=goal_worker_health.health(c)
    delivery=projection(c,actor)
    value['delivery']={'counts':delivery['counts'],'recent_errors':[r['error_code'] for r in delivery['recent'] if r['error_code']],'phone_delivery':'not_verified'}
    return value
