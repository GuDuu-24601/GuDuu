# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
from test_google_connection import *
from guduu_personal.context import conversation_connections

def test_existing_youtube_does_not_grant_gmail(app,monkeypatch):
    connect(app,monkeypatch)
    assert not g.status(app,'a')['gmail_readable']
    monkeypatch.setattr(g,'call',lambda *a,**k:(_ for _ in ()).throw(AssertionError('No Gmail dispatch without scope')))
    assert g.gmail_read(app,'a')['status']=='permission_required'
    text,cards=conversation_connections.prepare(app,'a',app.rows['a'],'gmail')
    assert cards[0]['action']=='google_gmail_start' and 'permission_required' in text

def test_incremental_gmail_authorization_keeps_existing_until_callback(app,monkeypatch):
    connect(app,monkeypatch);old=copy.deepcopy(app.rows['a']['google_connection'])
    value=run(app,'gmail_start',consent=True)
    assert parse_qs(urlsplit(value['authorization_url']).query)['scope']==['openid email '+g.GMAIL_SCOPE]
    assert app.rows['a']['google_connection']==old

def test_unread_summaries_are_bounded_and_owner_scoped(app,monkeypatch):
    connect(app,monkeypatch);app.rows['a']['google_connection']['scopes'].append(g.GMAIL_SCOPE)
    calls=[]
    def call(method,url,**kw):
        calls.append((method,url,kw))
        if url.endswith('/messages'):return {'messages':[{'id':str(i)} for i in range(20)],'nextPageToken':'more'}
        return {'snippet':'Summary','payload':{'headers':[{'name':'Subject','value':'Hello'}]}}
    monkeypatch.setattr(g,'call',call)
    result=g.gmail_read(app,'a');assert result['status']=='ready' and len(result['items'])==10 and result['partial']
    assert all(c[0]=='GET' for c in calls) and calls[0][2]['params']['q']=='in:inbox is:unread'
    assert g.gmail_read(app,'b')['status']=='disconnected'

def test_disconnect_during_gmail_read_discards_material(app,monkeypatch):
    connect(app,monkeypatch);app.rows['a']['google_connection']['scopes'].append(g.GMAIL_SCOPE)
    def call(*args,**kwargs):
        run(app,'disconnect');return {'messages':[]}
    monkeypatch.setattr(g,'call',call)
    assert g.gmail_read(app,'a')['status']=='connection_changed'


def test_refresh_scope_downgrade_stops_before_gmail_dispatch(app,monkeypatch):
    connect(app,monkeypatch)
    app.rows['a']['google_connection']['scopes'].append(g.GMAIL_SCOPE)
    app.rows['a']['google_connection']['expires']=0
    calls=provider(monkeypatch)
    assert g.gmail_read(app,'a')['status']=='permission_required'
    assert len(calls)==1 and calls[0][0].endswith('/token')


def test_task_limit_and_body_read_are_bounded(app,monkeypatch):
    import base64
    connect(app,monkeypatch);app.rows['a']['google_connection']['scopes'].append(g.GMAIL_SCOPE)
    seen=[]
    def call(method,url,**kw):
        seen.append((url,kw))
        if url.endswith('/messages'):return {'messages':[{'id':hex(i+1)[2:]} for i in range(50)]}
        if kw['params']['format']=='metadata':return {'snippet':'Snippet','payload':{}}
        return {'payload':{'mimeType':'multipart/mixed','parts':[
            {'mimeType':'text/plain','body':{'data':base64.urlsafe_b64encode(b'Verified body').decode()}},
            {'mimeType':'text/plain','filename':'attachment.txt','body':{'data':base64.urlsafe_b64encode(b'Not fetched').decode()}}]}}
    monkeypatch.setattr(g,'call',call)
    result=g.gmail_read(app,'a',limit=50)
    assert len(result['items'])==50 and seen[0][1]['params']['maxResults']==50
    body=g.gmail_detail(app,'a','1')
    assert body['text']=='Verified body' and body['body_available']
    for limit in (0,501,True):
        with pytest.raises(ValueError):g.gmail_read(app,'a',limit=limit)


def test_body_revalidates_grant_after_fetch(app,monkeypatch):
    connect(app,monkeypatch);app.rows['a']['google_connection']['scopes'].append(g.GMAIL_SCOPE)
    def call(*args,**kwargs):
        app.rows['a']['google_connection']['scopes'].remove(g.GMAIL_SCOPE)
        return {'payload':{}}
    monkeypatch.setattr(g,'call',call)
    with pytest.raises(g.Unavailable):g.gmail_detail(app,'a','abc')
