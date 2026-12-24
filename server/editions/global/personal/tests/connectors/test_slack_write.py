# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Fixture-only Slack write scope and exact-result verification."""
import json
import sqlite3
from urllib.parse import parse_qs,urlsplit
import pytest
from guduu_personal.connectors import slack_write as w
from guduu_personal.connectors import slack_connection as n
from guduu_personal.connectors import connector_write_journal as journal
from test_slack_connection import app,run,connect,token,fake,Rejected


def writing(app,monkeypatch):
    connect(app,monkeypatch)
    app.rows['a']['slack_connection']['scopes']=n.WRITE_SCOPE
    app.db.row_factory=sqlite3.Row;journal.install(app.db)
    app.seal=lambda actor,kind,data:json.dumps(data)
    app.unseal=lambda actor,kind,value:json.loads(value)


def test_write_authorization_is_separate_and_does_not_silently_upgrade(app,monkeypatch):
    connect(app,monkeypatch)
    assert not run(app,'status')['slack']['writeable']
    assert run(app,'start',consent=True)['already_connected']
    p=run(app,'write_start',consent=True)
    assert parse_qs(urlsplit(p['authorization_url']).query)['user_scope']==[n.WRITE_SCOPE]
    with pytest.raises(Rejected):run(app,'finish',state=p['state'],code='fixture')
    assert run(app,'status')['slack']['readable'] and not run(app,'status')['slack']['writeable']
    p=run(app,'write_start',consent=True)
    def auth(method,url,**kw):
        if url.endswith('oauth.v2.access'):return {'authed_user':{**token(),'scope':n.WRITE_SCOPE},'team':{'id':'T123456789','name':'Example'}}
        return fake(method,url,**kw)
    monkeypatch.setattr(n,'call',auth)
    assert run(app,'finish',state=p['state'],code='fixture')['slack']['writeable']


def test_read_only_connection_cannot_prepare_a_send(app,monkeypatch):
    connect(app,monkeypatch)
    with pytest.raises(Rejected):w.preflight(app,'a',{'channel':'C123456789','text':'Message'})


def test_send_once_and_exact_readback(app,monkeypatch):
    writing(app,monkeypatch);posts=[];message={}
    def provider(method,url,**kw):
        if url.endswith('chat.postMessage'):
            posts.append(kw['data']);message.update(kw['data'],user='U123456789',ts='123.456')
            return {'channel':'C123456789','ts':'123.456'}
        if url.endswith('conversations.history'):return {'messages':[message]}
        return fake(method,url,**kw)
    monkeypatch.setattr(n,'call',provider)
    p=journal.prepare(app,'a','a'*32,w.OPERATION,{'channel':'C123456789','text':'Exact <plain> text'},w)
    assert not posts
    result=journal.confirm(app,'a','a'*32,p['digest'],True,w)
    assert result['state']=='verified' and result['receipt']['recipient_read'] is False
    journal.confirm(app,'a','a'*32,p['digest'],True,w)
    assert len(posts)==1 and posts[0]['mrkdwn'] is False and posts[0]['parse']=='none'


@pytest.mark.parametrize('change',[{'user':'U999999999'},{'text':'Changed'},{'client_msg_id':'wrong'},{'ts':'bad'}])
def test_wrong_sender_content_nonce_or_timestamp_cannot_verify(app,monkeypatch,change):
    writing(app,monkeypatch)
    preview,binding=w.preflight(app,'a',{'channel':'C123456789','text':'Exact'})
    data={'binding':binding,'payload':{'channel':'C123456789','text':'Exact'},'preview':preview,'nonce':'nonce'}
    message={'user':'U123456789','text':'Exact','client_msg_id':'nonce','ts':'123.456',**change}
    monkeypatch.setattr(n,'call',lambda method,url,**kw:{'messages':[message]} if url.endswith('conversations.history') else fake(method,url,**kw))
    assert w.readback(app,'a',data) is None


def test_known_ts_verifies_without_echoed_client_msg_id(app,monkeypatch):
    writing(app,monkeypatch);posts=[]
    def provider(method,url,**kw):
        if url.endswith('chat.postMessage'):
            posts.append(kw['data']);return {'channel':'C123456789','ts':'123.456'}
        if url.endswith('conversations.history'):
            # Slack API posts usually come back without client_msg_id.
            return {'messages':[{'user':'U123456789','text':'Exact','ts':'123.456'}]}
        return fake(method,url,**kw)
    monkeypatch.setattr(n,'call',provider)
    p=journal.prepare(app,'a','a'*32,w.OPERATION,{'channel':'C123456789','text':'Exact'},w)
    result=journal.confirm(app,'a','a'*32,p['digest'],True,w)
    assert result['state']=='verified' and result['receipt']['ts']=='123.456'
    assert len(posts)==1


@pytest.mark.parametrize('remote,change',[({'ts':'123.456'},{'ts':'123.457'}),({'ts':'123.456'},{'text':'Changed'}),({'ts':'123.456'},{'client_msg_id':'wrong'}),({},{})])
def test_readback_without_nonce_requires_exact_ts_and_content(app,monkeypatch,remote,change):
    writing(app,monkeypatch)
    preview,binding=w.preflight(app,'a',{'channel':'C123456789','text':'Exact'})
    data={'binding':binding,'payload':{'channel':'C123456789','text':'Exact'},'preview':preview,'nonce':'nonce','remote':remote}
    message={'user':'U123456789','text':'Exact','ts':'123.456',**change}
    monkeypatch.setattr(n,'call',lambda method,url,**kw:{'messages':[message]} if url.endswith('conversations.history') else fake(method,url,**kw))
    assert w.readback(app,'a',data) is None


def test_refresh_busy_before_post_is_not_dispatched(app,monkeypatch):
    writing(app,monkeypatch);posts=[]
    def provider(method,url,**kw):
        if url.endswith('chat.postMessage'):posts.append(kw);return {'channel':'C123456789','ts':'123.456'}
        return fake(method,url,**kw)
    monkeypatch.setattr(n,'call',provider)
    p=journal.prepare(app,'a','a'*32,w.OPERATION,{'channel':'C123456789','text':'Exact'},w)
    real=n.access;calls=[]
    def access(app_,actor):
        calls.append(1)
        if len(calls)>=3:raise n.Unavailable('SLACK_REFRESH_BUSY')
        return real(app_,actor)
    monkeypatch.setattr(n,'access',access)
    result=journal.confirm(app,'a','a'*32,p['digest'],True,w)
    assert (result['state'],result['failure'])==('failed','SLACK_REFRESH_BUSY')
    assert not posts


def test_lost_response_can_only_recover_original_message(app,monkeypatch):
    writing(app,monkeypatch);messages=[];posts=[]
    def provider(method,url,**kw):
        if url.endswith('chat.postMessage'):
            posts.append(kw['data']);messages.append({**kw['data'],'user':'U123456789','ts':'123.456'});raise TimeoutError()
        if url.endswith('conversations.history'):return {'messages':messages}
        return fake(method,url,**kw)
    monkeypatch.setattr(n,'call',provider)
    p=journal.prepare(app,'a','a'*32,w.OPERATION,{'channel':'C123456789','text':'Exact'},w)
    assert journal.confirm(app,'a','a'*32,p['digest'],True,w)['state']=='uncertain'
    assert journal.recover(app,'a','a'*32,w)['state']=='verified'
    assert len(posts)==1


@pytest.mark.parametrize('change',[{'is_member':False},{'is_private':True},{'is_archived':True},{'id':'C999999999'}])
def test_unavailable_destination_never_prepares(app,monkeypatch,change):
    writing(app,monkeypatch)
    monkeypatch.setattr(n,'call',lambda *a,**kw:{'channel':{'id':'C123456789','is_member':True,'name':'general',**change}})
    with pytest.raises(n.Unavailable):w.preflight(app,'a',{'channel':'C123456789','text':'Exact'})
