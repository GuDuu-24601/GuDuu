# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Confirmed plain-text posts to existing joined public Slack channels only."""
import html
import re
from guduu_personal.connectors import connector_write_journal as journal
from guduu_personal.connectors import slack_connection as slack

OPERATION='slack.message'


def validate(payload):
    if type(payload) is not dict or set(payload)!={'channel','text'}:raise ValueError('INVALID_WRITE')
    if type(payload['channel']) is not str or not re.fullmatch('C[A-Z0-9]{8,30}',payload['channel']):raise ValueError('INVALID_CHANNEL')
    text=payload['text']
    if type(text) is not str or not text.strip() or len(text)>4000 or '\x00' in text:raise ValueError('INVALID_TEXT')
    return dict(payload)


def binding(account):
    g=account.get('slack_connection',{})
    if not slack.binding(account) or 'chat:write' not in set(str(g.get('scopes','')).split(',')):return ''
    return slack.binding(account)


def credentials(app,actor,expected=None):
    token,generation=slack.access(app,actor)
    with app.database() as c:
        a=app.account(c,actor);g=a.get('slack_connection',{})
        if binding(a)!=generation or (expected is not None and expected!=generation):raise app.Rejected('SLACK_WRITE_PERMISSION_REQUIRED',409)
        user,team=g.get('user_id',''),g.get('team_id','')
    if app.identify()!=actor:raise app.Rejected('LOGIN_REQUIRED',401)
    return token,generation,user,team


def destination(token,channel):
    info=slack.call('GET','https://slack.com/api/conversations.info',token=token,params={'channel':channel}).get('channel',{})
    if info.get('id')!=channel or not info.get('is_member') or info.get('is_private') or info.get('is_archived'):
        raise slack.Unavailable('SLACK_CHANNEL_UNAVAILABLE')
    return str(info.get('name',''))[:200]


def preflight(app,actor,payload):
    payload=validate(payload)
    token,generation,user,team=credentials(app,actor)
    title=destination(token,payload['channel'])
    credentials(app,actor,generation)
    return {'channel':payload['channel'],'channel_name':title,'workspace_id':team,'sender_id':user,'text':payload['text']},generation


def dispatch(app,actor,data):
    with journal.before_write():
        token,generation,user,team=credentials(app,actor,data['binding'])
        p=data['payload'];title=destination(token,p['channel'])
        if data['preview']!={'channel':p['channel'],'channel_name':title,'workspace_id':team,'sender_id':user,'text':p['text']}:
            raise slack.Unavailable('SLACK_TARGET_CHANGED')
        credentials(app,actor,generation)
    result=slack.call('POST','https://slack.com/api/chat.postMessage',token=token,data={
        'channel':p['channel'],'text':p['text'],'client_msg_id':data['nonce'],
        'mrkdwn':False,'parse':'none','unfurl_links':False,'unfurl_media':False})
    ts=result.get('ts','')
    if result.get('channel')!=p['channel'] or type(ts) is not str or not re.fullmatch(r'[0-9]{1,20}\.[0-9]{1,10}',ts):
        raise slack.Unavailable('SLACK_WRITE_UNCONFIRMED')
    return {'channel':p['channel'],'ts':ts}


def readback(app,actor,data):
    token,generation,user,team=credentials(app,actor,data['binding'])
    p=data['payload'];destination(token,p['channel'])
    if user!=data['preview']['sender_id'] or team!=data['preview']['workspace_id']:return None
    slack.reserve_history(app,team)
    remote=data.get('remote') or {};params={'channel':p['channel'],'limit':15}
    if remote.get('ts'):params.update(oldest=remote['ts'],latest=remote['ts'],inclusive='true')
    result=slack.call('GET','https://slack.com/api/conversations.history',token=token,params=params)
    credentials(app,actor,generation)
    for message in result.get('messages',[])[:15]:
        if message.get('user')!=user:continue
        if remote.get('ts'):
            # The exact channel+ts from the post receipt identifies the message;
            # Slack usually does not echo client_msg_id for API posts. A
            # client_msg_id that is present must still match.
            if message.get('ts')!=remote['ts']:continue
            if 'client_msg_id' in message and message['client_msg_id']!=data['nonce']:continue
        elif message.get('client_msg_id')!=data['nonce']:continue
        text=message.get('text')
        if type(text) is not str or (text!=p['text'] and html.unescape(text)!=p['text']):continue
        ts=message.get('ts','')
        if type(ts) is not str or not re.fullmatch(r'[0-9]{1,20}\.[0-9]{1,10}',ts):continue
        return {'provider':'slack','channel':p['channel'],'ts':ts,'sender_id':user,
                'verification':'provider_message_readback','recipient_read':False}
    # Bounded/incomplete history never proves a failed write or permits resending.
    return None
