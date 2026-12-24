# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Receive owner-bound Slack saved-message signals without retaining message text."""
import hashlib
import hmac
import json
import re
import time

PATH = '/personal-ai/slack/events'
TOPIC = 'saved_message'


def install(c):
    from guduu_personal.connectors import google_event_inbox
    google_event_inbox.install(c)
    c.execute("""CREATE TABLE IF NOT EXISTS personal_event_subscriptions(
        owner_key TEXT PRIMARY KEY, actor TEXT UNIQUE NOT NULL, generation TEXT NOT NULL, subscribed INTEGER NOT NULL)""")
    c.execute("""CREATE TABLE IF NOT EXISTS personal_event_receipts(
        actor TEXT NOT NULL, item TEXT NOT NULL, received INTEGER NOT NULL, PRIMARY KEY(actor,item))""")

    c.execute("""CREATE TABLE IF NOT EXISTS personal_event_feedback(
        actor TEXT NOT NULL, notice TEXT NOT NULL, useful INTEGER NOT NULL, PRIMARY KEY(actor,notice))""")


def feedback(app,actor,body):
    if (set(body)!={'action','revision','notice','useful'} or type(body['notice']) is not str
            or not re.fullmatch('[a-f0-9]{64}',body['notice']) or type(body['useful']) is not bool):
        raise app.Rejected('INVALID_REQUEST')
    with app.database() as c:
        row=c.execute("SELECT document FROM personal_goal_outbox WHERE actor=? AND id=? AND state='sent'",
                      (actor,body['notice'])).fetchone()
        if not row or app.unseal(actor,'goal-notice:'+body['notice'],row[0]).get('kind')!=TOPIC:
            raise app.Rejected('NOTICE_NOT_FOUND',404)
        if app.identify()!=actor:raise app.Rejected('LOGIN_REQUIRED',401)
        c.execute('INSERT INTO personal_event_feedback VALUES(?,?,?) ON CONFLICT(actor,notice) DO UPDATE SET useful=excluded.useful',
                  (actor,body['notice'],int(body['useful'])))
        return {'notice':body['notice'],'useful':body['useful']}


def owner_key(team, user):
    return hashlib.sha256((team + ':' + user).encode()).hexdigest()


def subscribe(app, c, actor, account, enabled):
    from guduu_personal.connectors import slack_connection
    c.execute('DELETE FROM personal_event_subscriptions WHERE actor=?', (actor,))
    if enabled:
        grant = account.get('slack_connection', {})
        if not slack_connection.binding(account) or 'stars:read' not in grant['scopes'].split(','):
            raise app.Rejected('SLACK_SAVED_MESSAGE_PERMISSION_REQUIRED', 409)
        key = owner_key(grant['team_id'], grant['user_id'])
        existing = c.execute('SELECT actor FROM personal_event_subscriptions WHERE owner_key=?', (key,)).fetchone()
        if existing:
            raise app.Rejected('CONNECTION_ALREADY_BOUND', 409)
        c.execute('INSERT INTO personal_event_subscriptions VALUES(?,?,?,?)', (key, actor, grant['generation'],int(time.time())))


def receive(app, request):
    from guduu_personal.connectors import slack_connection
    config = slack_connection.config() or {}
    secret = config.get('signing_secret')
    if not secret or not config.get('api_app_id'):
        raise app.Rejected('EVENTS_UNAVAILABLE', 503)
    timestamp = request.headers.get('X-Slack-Request-Timestamp', '')
    now = int(time.time())
    if not re.fullmatch(r'[0-9]{10}', timestamp) or abs(now-int(timestamp)) > 300:
        raise app.Rejected('INVALID_EVENT', 403)
    raw = request.stream.read(65537)
    if len(raw) > 65536:
        raise app.Rejected('EVENT_TOO_LARGE', 413)
    signature = 'v0=' + hmac.new(secret.encode(), b'v0:'+timestamp.encode()+b':'+raw, hashlib.sha256).hexdigest()
    supplied = request.headers.get('X-Slack-Signature', '')
    if not re.fullmatch(r'v0=[a-f0-9]{64}', supplied) or not hmac.compare_digest(signature, supplied):
        raise app.Rejected('INVALID_EVENT', 403)
    try:
        data = json.loads(raw)
    except (ValueError, UnicodeError):
        raise app.Rejected('INVALID_EVENT') from None
    if not isinstance(data, dict):
        raise app.Rejected('INVALID_EVENT')
    if data.get('type') == 'url_verification':
        challenge = data.get('challenge')
        if not isinstance(challenge, str) or len(challenge)>256:
            raise app.Rejected('INVALID_EVENT')
        return {'challenge':challenge}
    event_time = data.get('event_time')
    if type(event_time) is not int or not now-300 <= event_time <= now+30:
        return {}
    if data.get('type') != 'event_callback' or data.get('api_app_id') != config['api_app_id']:
        return {}
    event = data.get('event')
    if not isinstance(event, dict) or event.get('type') != 'star_added':
        return {}
    item = event.get('item')
    if not isinstance(item, dict) or item.get('type') != 'message':
        return {}
    team, user = data.get('team_id'), event.get('user')
    message = item.get('message')
    if not isinstance(message, dict):
        return {}
    fields = [(team,r'T[A-Z0-9]+'),(user,r'[UW][A-Z0-9]+'),(item.get('channel'),r'[CDG][A-Z0-9]+'),
              (message.get('ts'),r'[0-9]+\.[0-9]+')]
    if any(not isinstance(v,str) or len(v)>64 or not re.fullmatch(pattern,v) for v,pattern in fields):
        return {}
    with app.database() as c:
        row = c.execute('SELECT actor,generation,subscribed FROM personal_event_subscriptions WHERE owner_key=?',
                        (owner_key(team,user),)).fetchone()
        if row:
            actor, generation, subscribed = row
            if event_time < subscribed:return {}
            account = app.account(c,actor)
            if account.get('enabled') and slack_connection.binding(account)==generation:
                accept(app,c,actor,item['channel'],message['ts'],now)
    return {}


def accept(app,c,actor,channel,stamp,now):
    from guduu_personal.goals import goal_followup
    from guduu_personal.goals import goal_notifications
    policy = goal_followup.settings(app,c,actor).get('saved_message_notices', {})
    if not policy.get('enabled') or not goal_notifications.settings(app,c,actor)['enabled']:
        return
    item = hashlib.sha256((channel+':'+stamp).encode()).hexdigest()
    latest = c.execute('SELECT MAX(received) FROM personal_event_receipts WHERE actor=? AND received>0',
                       (actor,)).fetchone()[0]
    allowed = now >= policy['paused_until'] and (latest is None or now-latest >= policy['min_interval'])
    inserted = c.execute('INSERT OR IGNORE INTO personal_event_receipts VALUES(?,?,?)',
                         (actor,item,now if allowed else 0)).rowcount
    if allowed and inserted:
        goal_notifications.enqueue(app,c,actor,'slack-saved:'+item,TOPIC)
