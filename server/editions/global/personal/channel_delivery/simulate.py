# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""One synthetic run, no inherited service environment, network, or data files."""
import json
import socket
import sqlite3
import sys
import time
from pathlib import Path
from types import SimpleNamespace
from contextlib import contextmanager


def deny(*args, **kwargs):
    raise RuntimeError('offline')


def run(plan, checkpoint=None, single=False):
    from guduu_personal.goals import goal_automation as flow, goal_followup, idea_board, goal_operations as ops
    if (not isinstance(plan,dict) or set(plan)!={'title','completion_criteria','steps'}
            or not isinstance(plan['steps'],list) or not 1<=len(plan['steps'])<=6):
        raise ValueError
    decision=dict(plan,action='create',id='',revision='',evidence=plan['title'],next_step='')
    if not goal_followup.valid(decision):
        raise ValueError
    for step in plan['steps']:
        op=step.get('operation',{})
        if (step['owner']!='ai' or op.get('name') not in ('gmail.read','notion.search','dropbox.list')
                or op.get('acceptance')!='read_ready'):
            raise ValueError
    actor='synthetic'
    c=sqlite3.connect(':memory:')
    c.row_factory=sqlite3.Row
    idea_board.install(c)
    goal_followup.install(c)
    flow.install(c)
    c.execute('CREATE TABLE turns(actor TEXT,id TEXT,thread TEXT,status TEXT,created REAL,document TEXT)')
    c.execute('CREATE TABLE deleted_conversations(actor TEXT,id TEXT)')
    @contextmanager
    def database(**kwargs):
        with c:
            yield c
    def unseal(a,k,v):
        x,y,value=json.loads(v)
        if (x,y)!=(a,k):
            raise ValueError
        return value
    host=SimpleNamespace(database=database,account=lambda c,a:{'enabled':a==actor},
        identify=lambda:actor,seal=lambda a,k,v:json.dumps([a,k,v]),unseal=unseal,Rejected=ValueError)
    # These adapters exist only in this disposable interpreter.
    ops.binding=lambda app,a,op:'synthetic:'+op['name']
    calls=[]
    def read(name):
        calls.append(name)
        item={'gmail.read':dict(subject='極光項目周報'), 'notion.search':dict(title='極光項目周報 · 執行清單'),
              'dropbox.list':dict(name='極光項目交付清單.pdf')}[name]
        return dict(status='ready',partial=False,items=[item])
    ops.google_connection.gmail_read=lambda *args:read('gmail.read')
    ops.notion_connection.read=lambda *args:read('notion.search')
    ops.dropbox_connection.read=lambda *args:read('dropbox.list')
    tables=('personal_ideas','personal_goal_grants','personal_goal_runs')
    if checkpoint:
        for table in tables:
            for values in checkpoint[table]:
                c.execute('INSERT INTO '+table+' VALUES ('+','.join('?' for _ in values)+')',values)
        c.commit()
        goal=checkpoint['goal']
        _,record=flow.load(host,c,actor,goal)
        current = record['goal']
        steps = current['milestones']
        if (current['title'] != plan['title'] or current['completion_criteria'] != plan['completion_criteria']
                or len(steps) != len(plan['steps']) or type(checkpoint['done']) is not int
                or not 0 < checkpoint['done'] < len(steps)):
            raise ValueError
        for index, (step, expected) in enumerate(zip(steps, plan['steps'])):
            linked = [steps[d]['id'] for d in expected['depends_on']]
            if (step['completed'] is not (index < checkpoint['done'])
                    or step['depends_on'] != linked
                    or any(step[k] != expected[k] for k in ('title','criteria','owner','operation'))):
                raise ValueError
    else:
        goal=goal_followup.apply(host,c,actor,'private','request',plan['title'],decision)
        row,_=flow.load(host,c,actor,goal)
        flow.approve(host,actor,dict(action='goal_automation',goal=goal,revision=row['revision'],
            enabled=True,max_actions=len(plan['steps']),finish='all_verified'))
    if single:
        if flow.tick(host,time.time(),only=(actor,goal))!=1:
            raise ValueError
        _,current=flow.load(host,c,actor,goal)
        done=[s for s in current['goal']['milestones'] if s['completed']]
        if len(done)!=len(calls) + (checkpoint['done'] if checkpoint else 0):
            raise ValueError
        if len(done)<len(plan['steps']):
            state={table:[list(r) for r in c.execute('SELECT * FROM '+table)] for table in tables}
            state.update(goal=goal,done=len(done))
            return dict(simulation=True,checkpoint=state,operations=calls)
    for _ in range(1 if single else len(plan['steps'])+1):
        flow.tick(host,time.time(),only=(actor,goal))
    _,record=flow.load(host,c,actor,goal)
    g=record['goal']
    if g['status']!='completed' or len(calls)!=(1 if single else len(plan['steps'])):
        raise ValueError
    evidence=g['completion_evidence']
    results=[]
    for step in evidence['steps']:
        result=flow.result(host,actor,dict(action='goal_automation_result',run=step['run']))['goal_result']
        if result['state']!='succeeded':
            raise ValueError
        item=result['result']['items'][0]
        results.append(next(iter(item.values())))
    return dict(verified=True,simulation=True,operations=calls,evidence=evidence,results=results)


if __name__=='__main__':
    # Isolated interpreter, same engine as the listener. No private engine copy.
    personal = Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(personal))
    if personal.parts[-3:] == ('editions', 'global', 'personal'):
        root = personal.parents[2]
        sys.path.extend([str(root/'packages/weekly-usage'), str(root/'contracts')])
    socket.socket.connect=socket.socket.connect_ex=socket.getaddrinfo=socket.create_connection=deny
    try:
        request=json.load(sys.stdin)
        if sys.argv[1:]==['advance']:
            result=run(request['plan'],request['checkpoint'],True)
        else:
            result=run(request)
        print(json.dumps(result))
    except (KeyError,ValueError,TypeError,IndexError):
        print(json.dumps(dict(verified=False,simulation=True)))
