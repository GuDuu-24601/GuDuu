# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
import copy
import time
from guduu_personal.memory import memory_views as views
from guduu_personal.catalog import personal_tools


def item(ident,**extra):
    return dict(id=ident,content='Private '+ident,enabled=True,expires_at=None,**extra)


def test_explicit_reads_exclude_disabled_and_expired_and_do_not_mutate():
    disabled=item('disabled');disabled['enabled']=False
    expired=item('expired');expired['expires_at']=time.time()-1
    account={'memories':[item('active'),disabled,expired]};before=copy.deepcopy(account)
    assert views.owner_entries(account,natural=False)==[{'id':'active','content':'Private active'}]
    assert account==before


def test_natural_blocked_topics_do_not_reappear_and_modes_stay_isolated():
    account={'memories':[item('explicit')],'natural_memory':{
        'facts':[dict(id='ok',content='Natural fact',key='safe'),dict(id='gone',content='Forgotten',key='blocked')],
        'blocked':['blocked']}}
    before=copy.deepcopy(account)
    assert personal_tools.snapshot(account,True)['memories']==[dict(id='ok',content='Natural fact')]
    assert personal_tools.snapshot(account,False)['memories']==[dict(id='explicit',content='Private explicit')]
    assert account==before
    empty={};assert views.owner_entries(empty,natural=True)==[];assert empty=={}


def test_room_reads_never_include_owner_or_other_room_or_old_audience():
    account={'memories':[item('private')],'room_memories':{
        'one':{'memories':[item('current',audience='new'),item('old',audience='old')],'memory_suppressed':['hash']},
        'two':{'memories':[item('other',audience='new')]}}}
    before=copy.deepcopy(account)
    result=views.room_account(account,'one','new')
    assert [v['id'] for v in result['memories']]==['current']
    assert result['memory_suppressed']==['hash']
    result['memories'][0]['content']='changed locally'
    assert account==before
    account['room_memories']['one']['suggestions_enabled']=False
    assert views.room_account(account,'one','new')['memories']==[]
    assert views.room_account(account,'missing','new')['memories']==[]


def test_delivery_rechecks_eligibility_and_exact_memory_version():
    from guduu_personal.memory.memory_views import current_references
    record = item('saved', version=3)
    owner = {'memories': [record]}
    refs = [{'id': 'saved', 'version': 3}]
    assert current_references(owner, refs, natural=False)
    for mutation in (dict(enabled=False), dict(version=4), dict(expires_at=1)):
        assert not current_references({'memories': [dict(record, **mutation)]}, refs, natural=False)
    assert not current_references(owner, refs, natural=True)
    state = {'facts': [dict(record, key='private')], 'blocked': ['private']}
    assert not current_references({'natural_memory': state}, refs, natural=True)
