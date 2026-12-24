# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Real full-body context, scope, version and capacity gates for delivery review."""
import hashlib,json
from sqlalchemy import update
from test_task_review_transition import prepared,save,receipt,read
from guduu_node_org import channel_ai_quality as quality
from guduu_node_org.channel_ai_agent import review_document_context
from guduu_node_org.channel_ai_agent_schema import jobs


def complete_pair():
    a,c,d=prepared()
    # Contradiction occurs beyond the 200-character previews.
    texts=['# Plan\n'+'Intro. '*50+'\nDay 3: Vocabulary\nDay 4: Argument analysis',
           '# Matching template\n'+'Claims alignment. '*25+'\nDay 3: Argument analysis\nDay 4: Vocabulary']
    d['steps']=[]
    for i,content in enumerate(texts):
        doc=dict(id=str(i),title=str(i),content=content,sha256=hashlib.sha256(content.encode()).hexdigest(),kind='document')
        d['steps'].append(dict(title='save',status='completed',tool='draft',argument='',artifact=doc))
        page=json.dumps(dict(artifact=str(i),offset=0,text=content,next_offset=None))
        d['steps'].append(dict(title='read',status='completed',tool='inspect',argument=str(i),artifact=dict(content=page,kind='receipt')))
    d['pending']=None;quality.begin(d);save(c,d)
    return a,c,d


def test_complete_pair_is_sent_together_without_anchoring_notes():
    a,c,d=complete_pair();d['notes']='Both documents are definitely aligned';save(c,d)
    c.agent_generate.return_value={'state':'budget_paused','billing':'not_sent','budget':{}}
    assert a.tick()=='budget'
    payload=json.loads(c.agent_generate.call_args.args[5])
    assert len(payload['review_documents'])==2
    assert 'Day 3: Vocabulary' in payload['review_documents'][0]['content']
    assert 'Day 3: Argument analysis' in payload['review_documents'][1]['content']
    assert 'notes' not in payload and 'last_receipt' not in payload
    assert read(a,c)[1]['pending']['review_signature']==quality.signature(d)


def test_partial_reads_cannot_supply_full_context():
    a,c,d=complete_pair();d['steps'].pop()
    assert review_document_context(d) is None


def test_obsolete_prompt_cannot_approve_new_documents():
    a,c,d=complete_pair();d['pending']={'id':'a'*32,'prompt':'old summary'}
    with c.engine.begin() as conn:conn.execute(update(jobs).values(document=json.dumps(d)))
    c.agent_generate.return_value=receipt('review','[]')
    assert a.tick()=='ready'
    assert read(a,c)[1]['steps'][-1]['error']=='review_context_incomplete'
    assert read(a,c)[1]['quality']['stage']=='checking'


def test_full_evidence_over_capacity_stops_without_truncation(monkeypatch):
    a,c,d=complete_pair()
    monkeypatch.setattr('guduu_node_org.channel_ai_agent.PROMPT_CHARS',300)
    assert a.tick()=='waiting'
    c.agent_generate.assert_not_called()
    assert read(a,c)[1]['wait_cause']=='context'
    assert len(quality.outputs(read(a,c)[1]))==2


def test_changed_saved_body_invalidates_prior_review_binding():
    a,c,d=complete_pair();signature=quality.signature(d)
    d['steps'][0]['artifact']['content']='changed'
    d['steps'][0]['artifact']['sha256']=hashlib.sha256(b'changed').hexdigest()
    assert signature!=quality.signature(d)
    assert review_document_context(d) is None
