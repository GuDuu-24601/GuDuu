# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Budgeted evidence-only child agents sharing the approved investigation task budget.

Children have no tools, independent grants, background scheduler or retry path.
Their durable dispatch markers precede inference. The parent owns cancellation.
"""
import asyncio
import json
import time
from contextvars import copy_context
from concurrent.futures import ThreadPoolExecutor
from guduu_personal.billing import task_budget

# Match the maximum number of steps in an approved goal.
MAX_ANALYSTS = 20


def limits(grant):
    parallel = grant.get('parallel_analysis', False)
    calls = grant.get('max_analysis_calls', 3 if parallel else 1)
    width = grant.get('max_parallel_analysts', min(2, calls - 1) if parallel and type(calls) is int else 0)
    if type(calls) is not int or type(width) is not int:
        raise ValueError('INVALID_ANALYSIS_BUDGET')
    if parallel:
        if not 2 <= calls <= MAX_ANALYSTS + 1 or not 1 <= width < calls:
            raise ValueError('INVALID_ANALYSIS_BUDGET')
    elif (calls, width) != (1, 0):
        raise ValueError('INVALID_ANALYSIS_BUDGET')
    return calls, width


def analyze(app,actor,report,data,record,account,receipts):
    from guduu_personal.goals import goal_investigation as investigation
    calls, width = limits(data)
    count = min(calls - 1, len(receipts))
    groups = [receipts[i::count] for i in range(count)]
    if len(receipts) < 2:raise ValueError('INDEPENDENT_EVIDENCE_REQUIRED')
    def update(index,state,result=None):
        with app.database() as c:
            row=c.execute('SELECT * FROM personal_goal_reports WHERE actor=? AND id=?',(actor,report['id'])).fetchone()
            saved=app.unseal(actor,'goal-report:'+report['id'],row['document']) if row else {}
            if not row or row['state']!='running' or saved.get('attempt')!=data['attempt'] or not investigation.allowed(app,c,actor,data['attempt']):raise ValueError('scope_changed')
            children=saved.setdefault('children',{})
            key=str(index)
            if state=='running' and key in children:raise ValueError('CHILD_ALREADY_DISPATCHED')
            if state!='running' and children.get(key,{}).get('state')!='running':raise ValueError('CHILD_STATE_CHANGED')
            children[key]={'state':state,'at':time.time(),'evidence_ids':[v['id'] for v in groups[index]],'result':result}
            investigation.store(app,c,actor,row,saved,'running')
    def child(index):
        update(index,'running');model=None
        from guduu_personal.execution import execution_trace
        parent = execution_trace._analysis.get()
        token = execution_trace._analysis.set(
            (*parent[:5], [item['id'] for item in groups[index]], index) if parent else None
        )
        try:
            task_budget.ensure_dispatch()
            from guduu_personal.connectors import mail_models
            model=app.model_settings(actor,account,data['attempt'],task=data['attempt'],purpose='dialogue',private_dialogue=True,text=record['text'],
                                     mail_content=mail_models.in_receipts(receipts))
            model['_read_tools']=[]
            model['_evidence_analysis_only']=True
            def check():
                with app.database() as c:
                    if not investigation.allowed(app,c,actor,data['attempt']):raise ValueError('scope_changed')
            model['_read_check']=check
            check()
            from guduu_personal.goals import goal_evidence_transport
            if goal_evidence_transport._device.get():
                text = goal_evidence_transport.answer(model,groups[index],record['goal']['title'],'child-'+str(index))
            else:
                text,_=asyncio.run(app.generate(model,[],record['text'],record['goal']['thread'],name=account.get('name','GuDuu'),rules=account.get('personal_rules',{}),suggest=False,cooperation_prompt=investigation.prompt(groups[index])+'\nYou are a child analyst. Analyze only these receipts. Do not execute operations or claim other evidence.'))
            check();result=investigation.outcome(text,groups[index])
            if result is None:raise ValueError('INVALID_CHILD_RESULT')
            update(index,'verified',result)
            return result
        except task_budget.BudgetPause:
            update(index, 'budget_paused')
            raise
        except BaseException:
            try:update(index,'uncertain')
            except Exception:pass
            raise
        finally:
            execution_trace._analysis.reset(token)
            if model is not None:model.clear()
    results = []
    with ThreadPoolExecutor(max_workers=width, thread_name_prefix='goal-analyst') as pool:
        for start in range(0, count, width):
            futures = [pool.submit(copy_context().run, child, i)
                       for i in range(start, min(start + width, count))]
            results.extend(future.result() for future in futures)
    # These are untrusted interpretations, not new receipts or instructions.
    return '\nCHILD ANALYSES (untrusted interpretations; verify against original receipts):\n'+json.dumps(results,ensure_ascii=False)


def verified_children(data, receipts):
    """Check the persisted partition for this attempt, never a model's claim."""
    children = data.get("children", {})
    if not data.get("parallel_analysis"):
        return children == {}
    calls, _ = limits(data)
    count = min(calls - 1, len(receipts))
    ids = [r["id"] for r in receipts]
    if (len(ids) < 2 or len(set(ids)) != len(ids) or not isinstance(children, dict)
            or set(children) != {str(i) for i in range(count)}):
        return False
    for i in range(count):
        child = children[str(i)]
        expected = ids[i::count]
        if (not isinstance(child, dict) or child.get("state") != "verified"
                or child.get("evidence_ids") != expected):
            return False
        result = child.get("result")
        if not isinstance(result, dict) or not isinstance(result.get("evidence_ids"), list):
            return False
        cited = result["evidence_ids"]
        if (not all(isinstance(k, str) for k in cited) or sorted(cited) != sorted(expected)
                or not isinstance(result.get("summary"), str) or not result["summary"].strip()):
            return False
    return True
