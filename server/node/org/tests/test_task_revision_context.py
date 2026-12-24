# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Revision retains complete comparison evidence and stops unchanged read loops."""
import copy,hashlib,json
from test_task_review_context import complete_pair
from test_task_review_transition import save,read
from guduu_node_org import channel_ai_quality as quality
from guduu_node_org.channel_ai_agent import readback_documents_context,repeated_document_reads


def test_revision_retains_both_bodies_instead_of_last_page_only():
    a,c,d=complete_pair();d['quality']['stage']='drafting';save(c,d)
    c.agent_generate.return_value={'state':'budget_paused','billing':'not_sent','budget':{}}
    assert a.tick()=='budget'
    payload=json.loads(c.agent_generate.call_args.args[5])
    assert len(payload['readback_documents'])==2
    assert 'Day 3: Vocabulary' in payload['readback_documents'][0]['content']
    assert 'Day 3: Argument analysis' in payload['readback_documents'][1]['content']
    assert 'last_receipt' not in payload
    assert 'artifact_workflow' in payload


def test_source_reference_is_full_read_only_evidence_and_signature_bound():
    a,c,d=complete_pair();source=d['steps'][0]['artifact'];source['source_task']={'task':'source'}
    d['references']=[source];d['steps'].pop(0)
    before=quality.signature(d)
    assert len(readback_documents_context(d))==2
    quality.begin(d)
    report=[dict(id='1',status='failed',reason='Days differ',evidence=[
        dict(id=doc['id'],sha256=doc['sha256'],quote=doc['content'][-25:]) for doc in quality.context_documents(d)])]
    quality.report(d,json.dumps(report))
    assert d['quality']['repair_ids']==['1']
    source['sha256']='changed'
    assert quality.signature(d)!=before


def test_partial_source_is_not_injected_and_cannot_pass_final_review():
    from guduu_node_org.channel_ai_agent import review_document_context
    a,c,d=complete_pair();d['steps'][0]['artifact']['source_task']={'task':'source'}
    del d['steps'][1]
    assert len(readback_documents_context(d))==1
    assert review_document_context(d) is None


def test_three_unchanged_reads_stop_before_another_paid_call():
    a,c,d=complete_pair();d['quality']['stage']='drafting'
    pages=[copy.deepcopy(d['steps'][1]),copy.deepcopy(d['steps'][3])]
    d['steps']+=pages*3;save(c,d)
    assert repeated_document_reads(d)
    assert a.tick()=='waiting'
    c.agent_generate.assert_not_called()
    assert read(a,c)[1]['wait_cause']=='review'


def test_new_page_and_write_reset_repeat_streak():
    a,c,d=complete_pair();page=copy.deepcopy(d['steps'][-1]);d['steps'] += [page]*2
    assert not repeated_document_reads(d)
    d['steps'].append(copy.deepcopy(d['steps'][0]))
    assert not repeated_document_reads(d)


def test_revision_capacity_never_silently_drops_verified_bodies(monkeypatch):
    a,c,d=complete_pair();d['quality']['stage']='drafting';save(c,d)
    monkeypatch.setattr('guduu_node_org.channel_ai_agent.PROMPT_CHARS',300)
    assert a.tick()=='waiting'
    c.agent_generate.assert_not_called()
    assert read(a,c)[1]['wait_cause']=='context'


def test_revised_template_keeps_original_plan_but_not_obsolete_template():
    a,c,d=complete_pair()
    originals=[s['artifact'] for s in d['steps'] if s['tool']=='draft']
    for doc in originals:doc['source_task']={'task':'prior'}
    revised=dict(id='revised',title='template',parent='1',content='Corrected',sha256=hashlib.sha256(b'Corrected').hexdigest(),kind='document')
    d['steps'].append(dict(tool='draft',status='completed',artifact=revised))
    assert {doc['id'] for doc in quality.context_documents(d)}=={'0','revised'}
    assert {doc['id'] for doc in quality.outputs(d)}=={'revised'}
    assert originals[1]['content'].endswith('Day 4: Vocabulary')


def test_two_realistic_document_sizes_fit_without_dropping_bodies():
    a,c,d=complete_pair();d['quality']['stage']='drafting';d['loaded_skills']=['guduu-task','guduu-artifacts']
    for index,size in [(0,8725),(2,6207)]:
        doc=d['steps'][index]['artifact'];doc['content']='x'*size;doc['sha256']=hashlib.sha256(doc['content'].encode()).hexdigest()
        d['steps'][index+1]['artifact']['content']=json.dumps(dict(artifact=doc['id'],offset=0,text=doc['content'],next_offset=None))
    save(c,d);c.agent_generate.return_value={'state':'budget_paused','billing':'not_sent','budget':{}}
    assert a.tick()=='budget'
    prompt=c.agent_generate.call_args.args[5]
    assert len(prompt)<=20000 and len(prompt.encode())<=32000
    assert [len(doc['content']) for doc in json.loads(prompt)['readback_documents']]==[8725,6207]


def reading_pair(stage='drafting'):
    a,c,d=complete_pair();d['quality']['stage']=stage
    d['loaded_skills']=['guduu-task','guduu-artifacts']
    for index,size in [(0,8725),(2,6207)]:
        doc=d['steps'][index]['artifact'];doc['content']='x'*size
        doc['sha256']=hashlib.sha256(doc['content'].encode()).hexdigest()
        text=doc['content'] if index==0 else doc['content'][:2400]
        d['steps'][index+1]['artifact']['content']=json.dumps(dict(artifact=doc['id'],offset=0,text=text,next_offset=None if index==0 else 2400))
    return a,c,d


def test_partial_read_fits_and_retains_exact_cursor_without_full_body_duplication():
    a,c,d=reading_pair();original=copy.deepcopy(d);save(c,d)
    c.agent_generate.return_value={'state':'budget_paused','billing':'not_sent','budget':{}}
    assert a.tick()=='budget'
    prompt=c.agent_generate.call_args.args[5];payload=json.loads(prompt)
    assert len(prompt)<=20000 and len(prompt.encode())<=32000
    assert payload['verification']['pending_document_reads']==[{'id':'1','offset':2400}]
    assert {doc['id'] for doc in payload['documents']}=={'0','1'}
    assert 'readback_documents' not in payload and 'last_receipt' not in payload
    assert [t['name'] for t in payload['tools']]==['guduu.artifacts.read']
    assert read(a,c)[1]['steps']==original['steps']


def test_checking_partial_reads_never_receive_review_signature():
    a,c,d=reading_pair('checking');save(c,d)
    c.agent_generate.return_value={'state':'budget_paused','billing':'not_sent','budget':{}}
    assert a.tick()=='budget'
    assert 'review_signature' not in read(a,c)[1]['pending']
    assert 'review_documents' not in json.loads(c.agent_generate.call_args.args[5])


def test_revised_output_read_uses_new_identity_and_full_review_restores_both_bodies():
    a,c,d=reading_pair('repairing')
    revised=dict(id='revision',parent='1',title='Corrected template',kind='document',content='y'*8725)
    revised['sha256']=hashlib.sha256(revised['content'].encode()).hexdigest()
    d['steps'].append(dict(title='revision',tool='draft',status='completed',artifact=revised))
    save(c,d);c.agent_generate.return_value={'state':'budget_paused','billing':'not_sent','budget':{}}
    assert a.tick()=='budget'
    p=json.loads(c.agent_generate.call_args.args[5])
    assert p['verification']['pending_document_reads']==[{'id':'revision','offset':0}]
    assert {doc['id'] for doc in p['documents']}=={'0','revision'}
    d['steps'].append(dict(title='read',tool='inspect',argument='revision',status='completed',artifact=dict(kind='receipt',content=json.dumps(dict(artifact='revision',offset=0,text=revised['content'],next_offset=None)))))
    d['quality']['stage']='checking';save(c,d)
    from sqlalchemy import update
    from guduu_node_org.channel_ai_agent_schema import jobs
    with c.engine.begin() as conn:conn.execute(update(jobs).values(state='ready'))
    assert a.tick()=='budget'
    prompt=c.agent_generate.call_args.args[5];p=json.loads(prompt)
    assert len(prompt)<=20000 and len(prompt.encode())<=32000
    assert {doc['id'] for doc in p['review_documents']}=={'0','revision'}
    assert [len(doc['content']) for doc in p['review_documents']]==[8725,8725]
    assert 'review_signature' in read(a,c)[1]['pending']
    d['quality']['stage']='repairing';save(c,d)
    with c.engine.begin() as conn:conn.execute(update(jobs).values(state='ready'))
    assert a.tick()=='budget'
    p=json.loads(c.agent_generate.call_args.args[5])
    assert [len(doc['content']) for doc in p['readback_documents']]==[8725,8725]


def test_metadata_only_request_cannot_edit_or_approve_documents():
    from test_task_review_transition import receipt
    for action,argument in [('review','[]'),('tool',json.dumps({'name':'guduu.artifacts.update','arguments':{'id':'1','content':'Wrong'}})),('tool',json.dumps({'name':'guduu.artifacts.read','arguments':{'id':'1','offset':0}}))]:
        a,c,d=reading_pair();save(c,d)
        c.agent_generate.return_value=receipt(action,argument)
        assert a.tick()=='ready'
        saved=read(a,c)[1]
        assert saved['steps'][:-1]==d['steps']
        assert saved['steps'][-1]['error'].startswith('document_read_required')
        assert saved['total_tokens']==2
        assert saved['quality']['stage']=='drafting'


def test_metadata_only_request_reads_the_requested_next_page():
    from test_task_review_transition import receipt
    a,c,d=reading_pair()
    identity='1'*32;d['steps'][2]['artifact']['id']=identity
    page=json.loads(d['steps'][3]['artifact']['content']);page['artifact']=identity
    d['steps'][3]['artifact']['content']=json.dumps(page);save(c,d)
    c.agent_generate.return_value=receipt('tool',json.dumps({'name':'guduu.artifacts.read','arguments':{'id':identity,'offset':2400}}))
    assert a.tick()=='ready'
    saved=read(a,c)[1]
    assert saved['steps'][-1]['status']=='completed',saved['steps'][-1]
    page=json.loads(saved['steps'][-1]['artifact']['content'])
    assert page['offset']==2400 and page['next_offset']>2400
    assert saved['steps'][-1]['status']=='completed'


def test_oversized_document_reports_measured_length_and_keeps_saved_documents():
    from test_task_review_transition import receipt
    a,c,d=complete_pair();d['quality']['stage']='drafting';save(c,d)
    r=receipt('tool',json.dumps({'name':'guduu.artifacts.revise','arguments':{'id':'1','sha256':d['steps'][2]['artifact']['sha256'],'title':'template'}}))
    decision=json.loads(r['text']);decision['content']='x'*11109;r['text']=json.dumps(decision)
    c.agent_generate.return_value=r
    assert a.tick()=='ready'
    saved=read(a,c)[1];error=saved['steps'][-1]['error']
    assert '11109 characters' in error and 'maximum is 10000' in error and '4500' in error
    assert saved['steps'][:-1]==d['steps']
    assert saved['total_tokens']==2
    c.agent_generate.return_value={'state':'budget_paused','billing':'not_sent','budget':{}}
    assert a.tick()=='budget'
    p=json.loads(c.agent_generate.call_args.args[5])
    assert p['last_failure']['error']==error
    assert p['document_write_limits']['maximum_characters']==10000
    assert p['document_write_limits']['target_characters']==4500
    assert p['document_write_limits']['english_word_target']==550
    assert len(p['readback_documents'])==2


def test_second_oversized_reply_stops_instead_of_retrying_forever():
    from test_task_review_transition import receipt
    a,c,d=complete_pair();d['quality']['stage']='drafting';save(c,d)
    r=receipt('tool',{'name':'guduu.artifacts.revise','arguments':{}})
    decision=json.loads(r['text']);decision['content']='x'*11480;r['text']=json.dumps(decision)
    c.agent_generate.return_value=r
    assert a.tick()=='ready'
    assert a.tick()=='waiting'
    saved=read(a,c)[1]
    assert len(saved['steps'])==len(d['steps'])+2 and saved['total_tokens']==4
    assert a.tick()=='idle'
    assert c.agent_generate.call_count==2


def test_rejected_nested_draft_is_not_echoed_into_repair_context():
    a,c,d=complete_pair()
    d['quality']['stage']='drafting'
    invalid=json.dumps({'name':'guduu.artifacts.write','arguments':{'title':'Template','content':'duplicate draft ' * 600}})
    d['steps'].append(dict(title='Revise template',status='failed',tool='tool',argument=invalid,
                           started_at=1,finished_at=2,artifact=None,error='invalid_tool_arguments'))
    save(c,d)
    c.agent_generate.return_value={'state':'budget_paused','billing':'not_sent','budget':{}}
    assert a.tick()=='budget'
    prompt=json.loads(c.agent_generate.call_args.args[5])
    assert prompt['last_failure']['error']=='invalid_tool_arguments'
    assert 'duplicate draft' not in json.dumps(prompt)
    assert len(prompt['readback_documents'])==2
    assert read(a,c)[1]['steps'][-1]['argument']==invalid


def test_recover_orphan_with_verified_parent_and_keep_three_complete_bodies():
    from test_task_review_transition import receipt
    from guduu_node_org.channel_ai_agent import completion_issue
    a,c,d=complete_pair()
    d['quality']['stage']='drafting'
    d['loaded_skills']=['guduu-task','guduu-artifacts']
    d['steps'] += copy.deepcopy(d['steps'][2:4])
    for i,size in enumerate([8725,6207,5800]):
        doc=d['steps'][2*i]['artifact']
        doc.update(id=str(i)*32,content=chr(65+i)*size)
        doc['sha256']=hashlib.sha256(doc['content'].encode()).hexdigest()
        page=d['steps'][2*i+1]
        page.update(argument=doc['id'],artifact={'kind':'receipt','content':json.dumps(
            dict(artifact=doc['id'],offset=0,text=doc['content'],next_offset=None))})
    parent=d['steps'][2]['artifact']
    d['plan']['acceptance']=f"2. The revised template is saved as a child artifact of the existing Template (`{parent['id']}`)."
    d['plan']['acceptance'] += '\n3. Strictly between 1 and 5 English words.'
    d['quality']=quality.create(d['plan']);save(c,d)
    assert completion_issue(d,{'remaining':[]})
    def decide(tool,args):
        value=receipt('tool',dict(name=tool,arguments=args))
        parsed=json.loads(value['text']);parsed['content']='Corrected body'
        value['text']=json.dumps(parsed);return value
    c.agent_generate.return_value=decide('guduu.artifacts.write',{'title':'Orphan'})
    assert a.tick()=='ready'
    p=json.loads(c.agent_generate.call_args.args[5])
    assert [len(doc['content']) for doc in p['readback_documents']]==[8725,6207,5800]
    state,saved=read(a,c)
    assert 'child_revision_required' in saved['steps'][-1]['error']
    assert not saved['steps'][-1].get('artifact')
    c.agent_generate.return_value=decide('guduu.artifacts.revise',p['required_child_revision']['arguments'])
    assert a.tick()=='ready'
    state,saved=read(a,c)
    child=saved['steps'][-1]['artifact']
    assert child['parent']==parent['id'] and child['content']=='Corrected body'
    assert saved['steps'][2]['artifact']==parent


def test_negative_parent_instruction_does_not_bind_a_write():
    from guduu_node_org.channel_ai_agent import pending_child_parent
    parent={'id':'a'*32,'kind':'document'}
    data={'plan':{'acceptance':f"Do not save it as a child of Template (`{parent['id']}`)."},
          'references':[parent],'steps':[]}
    assert pending_child_parent(data) is None


def test_explicit_word_count_rejects_oversize_child_before_write():
    from test_task_review_transition import receipt
    a,c,d=complete_pair()
    parent=d['steps'][2]['artifact']
    parent['id']='a'*32
    bound=dict(name='guduu.artifacts.revise',arguments={k:parent[k] for k in ('id','title','sha256')})
    d['plan']['acceptance']='Strictly between 4 and 8 English words.'
    d['quality']['stage']='drafting'
    d['pending']={'id':'b'*32,'prompt':'revise','child_revision':bound}
    save(c,d)
    value=receipt('tool',bound);parsed=json.loads(value['text'])
    parsed['content']='One two three four five six seven eight.'
    value['text']=json.dumps(parsed);c.agent_generate.return_value=value
    assert a.tick()=='ready'
    step=read(a,c)[1]['steps'][-1]
    assert step['error'].startswith('child_word_count: 8') and not step.get('artifact')


def test_review_uses_saved_child_count_for_current_and_historical_report():
    _, _, data = complete_pair()
    parent = data['steps'][2]['artifact']
    parent['id'] = 'a'*32
    body = "Three well-read readers’ notes."
    child = dict(parent, id='b'*32, parent=parent['id'], content=body,
                 sha256=hashlib.sha256(body.encode()).hexdigest())
    data['steps'].append(dict(tool='draft', status='completed', artifact=child))
    clause = "The revised template total word count is strictly between 2 and 6 English words."
    plan = data['plan']
    plan['acceptance'] = f"The revised template is saved as a child artifact of the existing Template ({parent['id']}).\n{clause}"
    review = data['quality'] = quality.create(plan)
    quality.begin(data)
    evidence = [dict(id=child['id'], sha256=child['sha256'], quote='Three')]
    raw = [dict(id=c['id'], reason='Model estimates five.', status='passed', evidence=evidence) for c in review['checks']]
    quality.report(data, json.dumps(raw))
    assert review['stage'] == 'passed'
    assert '4 English words' in review['checks'][1]['reason']
    assert review['checks'][0]['reason'] == 'Model estimates five.'
    review['checks'][1]['reason'] = 'Historic estimate of five.'
    assert '4 English words' in quality.display(data)['checks'][1]['reason']
    assert review['checks'][1]['reason'] == 'Historic estimate of five.'
    oversized = dict(review['checks'][1], requirement=clause.replace('2 and 6','2 and 4'))
    assert quality.measured_checks(data,[oversized])[0]['status'] == 'failed'
    combined = dict(oversized, requirement=clause+' Also verify the examples.')
    assert quality.measured_checks(data,[combined]) == [combined]
