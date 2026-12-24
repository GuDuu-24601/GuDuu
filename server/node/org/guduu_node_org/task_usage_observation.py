# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Numeric task receipt projection; never authorizes, dispatches or prices work."""
import json
import hashlib

FIELDS=('input_tokens','output_tokens','cached_input_tokens','total_tokens')


def valid_usage(value):
    return (type(value) is dict and all(type(value.get(k)) is int and 0 <= value[k] <= 10**9 for k in FIELDS)
            and value['input_tokens']+value['output_tokens']==value['total_tokens']
            and value['cached_input_tokens']<=value['input_tokens'])


def initialize(data):
    data.setdefault('usage_records', {})
    data.setdefault('usage_historical_gap', False)
    data.setdefault('usage_legacy_total', 0)


def record(data, identity, receipt, *, phase):
    if 'usage_records' not in data:
        data['usage_historical_gap']=True
        data['usage_legacy_total']=max(0,data.get('total_tokens',0))
        data['usage_records']={}
    records=data['usage_records']
    usage=receipt.get('usage') if receipt else None
    value={'phase':phase,'usage':{k:usage[k] for k in FIELDS} if valid_usage(usage) else None,
           'state':'reported' if valid_usage(usage) else 'not_sent' if receipt and receipt.get('billing')=='not_sent' else 'unknown',
           'provisional':bool(receipt and (receipt.get('state')=='budget_paused' or receipt.get('selection_pending') is True))}
    old=records.get(identity)
    # A later lookup can resolve unknown usage, but cannot erase a known receipt.
    if old and old.get('state')=='reported':
        if value['state']=='unknown' and old.get('provisional') and receipt is not None:
            old['unresolved']=True
        elif value['state']=='reported':
            if old.get('provisional') and all(value['usage'][k]>=old['usage'][k] for k in FIELDS):
                records[identity]=value
            elif old['usage']!=value['usage']:
                old['conflict']=True
            else:old.pop('unresolved',None)
        return
    records[identity]=value


def merge(target, source):
    if 'usage_records' not in target:
        target['usage_historical_gap']=True
        target['usage_legacy_total']=max(0,target.get('total_tokens',0))
    initialize(target)
    if 'usage_records' not in source:
        target['usage_historical_gap']=True
        return
    for identity, receipt in source['usage_records'].items():
        record(target,identity,{'usage':receipt.get('usage'),'billing':receipt.get('state'),'state':'budget_paused' if receipt.get('provisional') else 'succeeded'},phase=receipt.get('phase','planning'))
        for flag in ('conflict','unresolved'):
            if receipt.get(flag):target['usage_records'][identity][flag]=True
    target['usage_historical_gap'] |= source.get('usage_historical_gap',False)


def view(data):
    records=data.get('usage_records',{})
    known={k:0 for k in FIELDS}
    unknown=0;reported=0
    for receipt in records.values():
        if valid_usage(receipt.get('usage')):
            reported+=1
            for k in FIELDS:known[k]+=receipt['usage'][k]
        if receipt.get('state')=='unknown' or receipt.get('conflict') or receipt.get('unresolved'):unknown+=1
    gap=data.get('usage_historical_gap','usage_records' not in data)
    legacy=max(0,data.get('usage_legacy_total',data.get('total_tokens',0) if 'usage_records' not in data else 0))
    return {'version':1,'scope':'plan_and_execution','known_input_tokens':known['input_tokens'],
            'known_output_tokens':known['output_tokens'],'known_total_tokens':known['total_tokens']+legacy,
            'known_cached_input_tokens':known['cached_input_tokens'],'legacy_total_tokens':legacy,
            'reported_receipts':reported,'unknown_receipts':unknown,'historical_gap':bool(gap),
            'complete':not gap and unknown==0,'coverage':'recorded_task_receipts_only'}


def loop_reason(steps):
    """Bounded repeated outcomes, including alternating cycles; no model calls."""
    def fingerprint(step):
        argument=step.get('argument','')
        try:argument=json.dumps(json.loads(argument),sort_keys=True,separators=(',',':'))
        except (ValueError,TypeError):pass
        artifact=step.get('artifact') or {}
        result=artifact.get('sha256') or hashlib.sha256(str(artifact.get('content','')).encode()).hexdigest()
        return step.get('tool'),argument,step.get('status'),result,step.get('error')
    for period in (1,2,3):
        recent=steps[-3*period:]
        if len(recent)!=3*period:continue
        values=[fingerprint(s) for s in recent]
        if values[:period]==values[period:2*period]==values[2*period:]:
            return '連續重複操作和相同結果，未取得新進展；已暫停，已有成果保留。'
    recent=steps[-4:]
    if len(recent)==4 and all(s.get('status')=='failed' and not s.get('artifact') for s in recent):
        return '連續四次操作失敗且沒有新成果；已暫停，請調整要求或處理失敗原因。'
    return None
