# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Premature model reviews cannot loop or bypass version-bound acceptance."""
import hashlib
import json
import pytest
from sqlalchemy import update
from guduu_node_org.channel_ai_agent_schema import jobs
from test_channel_ai_foreground import setup
from guduu_node_org import channel_ai_quality as quality


def prepared(stage='drafting'):
    a,c,d=setup()
    doc=dict(id='doc1',title='plan',content='Read five pages.',kind='document')
    doc['sha256']=hashlib.sha256(doc['content'].encode()).hexdigest()
    d.update(plan={'goal':'Reading plan','acceptance':'Save a reading plan','summary':'plan'},
             allowed_urls=[],references=[],input_references=[],remaining=['check'],
             steps=[dict(title='save',status='completed',tool='draft',argument='',artifact=doc)])
    d['quality']=quality.create(d['plan']);d['quality']['stage']=stage
    save(c,d)
    return a,c,d


def save(c,d):
    if d.get('quality',{}).get('stage')=='checking' and d.get('pending'):
        d['pending']['review_signature']=quality.signature(d)
    with c.engine.begin() as conn:conn.execute(update(jobs).values(document=json.dumps(d)))


def receipt(action,argument='[]'):
    return {'state':'succeeded','billing':'reported','usage':{'input_tokens':1,'output_tokens':1,'cached_input_tokens':0,'total_tokens':2},
            'text':json.dumps(dict(action=action,title='check',content='',argument=argument,remaining=[],notes=''))}


def read(a,c):
    with c.engine.connect() as conn:
        row=a.row(conn,'room');return row['state'],c.open(row)


@pytest.mark.parametrize('stage',['drafting','repairing'])
def test_early_review_begins_checks_without_accepting_unbound_report(stage):
    a,c,d=prepared(stage);c.agent_generate.return_value=receipt('review','not a report')
    assert a.tick()=='ready'
    state,saved=read(a,c)
    assert saved['quality']['stage']=='checking'
    assert saved['quality']['signature']==quality.signature(saved)
    assert saved['quality']['checks'][0]['status']=='pending'
    assert saved['steps'][-1]['status']=='completed'
    assert saved['steps'][-1]['tool']=='inspect'
    assert saved['total_tokens']==2


def test_bad_reports_stop_even_with_intervening_reads():
    a,c,d=prepared();quality.begin(d);save(c,d)
    c.agent_generate.return_value=receipt('review','[]')
    assert a.tick()=='ready'
    assert read(a,c)[1]['quality']['report_errors']==1
    c.agent_generate.return_value=receipt('inspect','doc1:0')
    assert a.tick()=='ready'
    c.agent_generate.return_value=receipt('review','[]')
    assert a.tick()=='waiting'
    state,saved=read(a,c)
    assert saved['quality']['stage']=='blocked'
    assert saved['quality']['report_errors']==2
    assert saved['steps'][0]['artifact']==d['steps'][0]['artifact']
    count=c.agent_generate.call_count
    a.tick()
    assert c.agent_generate.call_count==count


def test_version_mismatch_is_never_accepted():
    a,c,d=prepared();quality.begin(d);d['quality']['signature']='stale';save(c,d)
    c.agent_generate.return_value=receipt('review','[]')
    assert a.tick()=='ready'
    saved=read(a,c)[1]
    assert saved['steps'][-1]['error']=='review_version_changed'
    assert saved['quality']['checks'][0]['status']=='pending'


def test_missing_saved_documents_block_premature_review():
    a,c,d=prepared();d['steps']=[];save(c,d)
    r=receipt('review','[]');decision=json.loads(r['text']);decision['content']='An unverified review is not a deliverable';r['text']=json.dumps(decision)
    c.agent_generate.return_value=r
    assert a.tick()=='waiting'
    assert read(a,c)[1]['quality']['stage']=='blocked'
    assert not quality.outputs(read(a,c)[1])


def test_fresh_bound_report_still_requires_real_matching_evidence():
    a,c,d=prepared();quality.begin(d);doc=d['steps'][0]['artifact']
    report=[dict(id='1',status='passed',reason='Saved reading plan checked',
                 evidence=[dict(id=doc['id'],sha256=doc['sha256'],quote='Read five pages.')])]
    quality.report(d,json.dumps(report))
    assert d['quality']['stage']=='passed'
    assert d['quality']['approved_signature']==quality.signature(d)
    d['steps'][0]['artifact']['content']='Changed';d['quality']['stage']='checking'
    d['steps'][0]['artifact']['sha256']=hashlib.sha256(b'Changed').hexdigest()
    with pytest.raises(ValueError,match='review_version_changed'):quality.report(d,json.dumps(report))
