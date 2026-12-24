# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
import sqlite3

from guduu_personal.memory import history_recall
from guduu_personal.memory import memory
from guduu_personal.memory import memory_views
from guduu_personal.memory import natural_memory
from guduu_personal.catalog import personal_tools


def test_memory_and_conversation_tools_keep_distinct_sources():
    data = {'memories': [{'id': 'm', 'content': 'tea blossoms', 'origin': {'kind': 'manual'}}],
            'history': [{'role': 'user', 'content': 'tea kettle'}]}
    tools = {t.name: t for t in personal_tools.build(data)}
    query = {'query': 'tea'}
    assert tools['memory_search'].handler(query)['matches'] == data['memories']
    assert tools['memory_search'].handler({'query':'m'})['matches'] == data['memories']
    assert tools['conversation_search'].handler(query)['matches'] == [{'id': '0', 'content': 'tea kettle'}]


def test_owner_source_lookup_omits_foreign_deleted_and_failed_turns():
    db = sqlite3.connect(':memory:')
    db.execute('CREATE TABLE turns(actor,id,thread,status)')
    db.execute('CREATE TABLE deleted_conversations(actor,id)')
    db.executemany('INSERT INTO turns VALUES(?,?,?,?)', [
        ('one','t','side','succeeded'), ('two','t','foreign','succeeded'),
        ('two','other','secret','succeeded'), ('one','old','deleted','succeeded'),
        ('one','failed','side','uncertain')])
    db.execute("INSERT INTO deleted_conversations VALUES('one','deleted')")
    account = {'memories': [dict(id=t, source_turn=t, content='tea', enabled=True)
                            for t in ('t','other','old','failed')]}
    rows = memory_views.owner_entries(account, natural=False)
    result = memory_views.attach_origins(db,'one',account,rows,natural=False)
    assert [v['origin'] for v in result] == [
        {'kind':'conversation','turn':'t','thread':'side'}, *[{'kind':'unavailable'}]*3]


def test_manual_correction_removes_false_attribution_and_revokes_prior_history_scope():
    account = {}
    body = dict(id='a'*32, content='tea', enabled=True)
    memory.mutate(account,'memory_save',body,'chat','first')
    token = history_recall.privacy_token(account)
    account['history_recall'] = dict(privacy_token=token, enabled=True)
    updated = memory.mutate(account,'memory_save',dict(body,content='coffee'))
    assert (updated['source'], updated['source_turn']) == ('manual', None)
    assert memory.retrieve(account,'tea') == []
    assert history_recall.settings(account)['requires_review']
    memory.mutate(account,'memory_save',body,'chat','new')
    assert updated['source_turn'] == 'new'
    assert history_recall.privacy_token(account) != token


def test_matching_correction_retires_conflict_and_rejects_late_index_ids():
    data = natural_memory.state({})
    data['facts'] = [dict(id=key,key=key,content=value,preference=False)
                     for key,value in [('city','Oslo'),('address','Paris'),('blocked','Rome')]]
    data['blocked'] = ['blocked']
    epoch = data['epoch']
    item = dict(key='city',content='Oslo',evidence='Oslo',replace=['address'],preference=False,restore=False)
    changed,_ = natural_memory.apply(data,dict(kind='upsert',facts=[item],forget=[],question=''),'Oslo','correct')
    assert changed and epoch in data['retired']
    class Index:
        def recall(self,*args):
            return ['address','blocked','city']
    data['indexed'] = True
    assert [f['content'] for f in natural_memory.recall(Index(),'one',data,'city')[0]] == ['Oslo']


def test_source_question_uses_actual_previous_citation_and_current_version():
    account = {}
    item = memory.mutate(account,'memory_save',dict(id='a'*32,content='Oslo',enabled=True))
    ref = dict(id=item['id'],version=item['version'])
    turn = dict(status='succeeded',memory_refs=[ref],reply='Oslo [memory:'+item['id']+']')
    def sources():
        return memory_views.with_cited_sources(account,[],'你怎麼知道這個？',[turn],natural=False)
    assert sources() == [dict(**ref,content='Oslo')]
    turn['reply']='Oslo'
    assert not sources()
    turn['reply']='Oslo [memory:'+item['id']+']'
    memory.mutate(account,'memory_save',dict(id=item['id'],content='Paris',enabled=True))
    assert not sources()


def test_stale_import_preview_hidden_and_undo_invalidates_history():
    from guduu_personal.memory import memory_import
    account={'revision':'r1'}
    state=natural_memory.state(account)
    account['memory_import']=dict(id='i',epoch=state['epoch'],revision='r1',status='preview',items=['old'])
    assert memory_import.projection(account)['items']==['old']
    account['history_recall']=dict(enabled=True,privacy_token=history_recall.privacy_token(account))
    db=sqlite3.connect(':memory:')
    db.execute('CREATE TABLE turns(actor,status)')
    memory_import.rotate(account,db,'one',withdrawn=True)
    assert memory_import.projection(account)['items']==[]
    assert history_recall.settings(account)['requires_review']
    fact=dict(id='new',key='city',content='Oslo',turn='import:'+'b'*32)
    state['facts']=[fact]
    rows=memory_views.owner_entries(account,natural=True)
    assert memory_views.attach_origins(db,'one',account,rows,natural=True)[0]['origin']==dict(kind='import',record='b'*32)


def test_legacy_edit_does_not_claim_the_original_turn_as_evidence():
    account={'memories':[dict(id='m',version=2,source_turn='old',source='chat',content='new wording',enabled=True)]}
    rows=memory_views.owner_entries(account,natural=False)
    assert memory_views.attach_origins(None,'owner',account,rows,natural=False)[0]['origin']=={'kind':'unavailable'}


def test_natural_history_does_not_enter_confirmed_context_after_cohort_removal():
    from guduu_personal.context import history_continuity
    account={'memory_revision':1}
    turn={'memory_revision':1,'natural_epoch':'previous'}
    assert not history_continuity.compatible(turn,account,'main',natural=False)
    assert not natural_memory.compatible_account({'suggestions_enabled': True})
    assert not natural_memory.compatible_account({'suggestions_enabled': False})
    assert natural_memory.compatible_account({})
