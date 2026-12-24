# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Private same-task delivery packs with bounded, evidence-based value comparisons."""
import base64
import hashlib
import io
import json
import re
import unicodedata
import zipfile
from decimal import Decimal, InvalidOperation

PAIR=re.compile(r'(?<![\w])([\w\u4e00-\u9fff][\w\u4e00-\u9fff ()（）/\-]{0,35})\s*[:：]\s*([+\-]?\d[\d,]*(?:\.\d+)?)\s*([A-Za-z%％元\u4e07元萬元美元人民\u5e01人民幣人\u4e2a個件天日小\u65f6小時月年]*)(?=$|[\s,，。;；、)\]）])')
VALUE=re.compile(r'^\s*([+\-]?\d[\d,]*(?:\.\d+)?)\s*([^\d\s]{0,12})\s*$')


def fact(label,value,unit):
    label=unicodedata.normalize('NFKC',label).strip().casefold()
    if not label or len(label)>36:return None
    if len(value)>80 or not re.fullmatch(r'[+\-]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?',value):return None
    try:
        number=format(Decimal(value.replace(',','')),'f')
        if '.' in number:number=number.rstrip('0').rstrip('.')
        if Decimal(number)==0:number='0'
    except InvalidOperation:return None
    return label,number,unicodedata.normalize('NFKC',unit).strip()


def facts(artifact):
    source=artifact.get('edit_source');out={}
    def add(v):
        if v:out.setdefault(v[0],set()).add((v[1],v[2]))
    def walk(v):
        if type(v)==str:
            for m in PAIR.finditer(v):add(fact(*m.groups()))
        elif type(v)==list:
            for x in v:walk(x)
        elif type(v)==dict:
            for row in v.get('rows',[]) if type(v.get('rows'))==list else []:
                if type(row)==list and len(row)==2 and type(row[0])==str and type(row[1]) in (str,int,float):
                    match=VALUE.fullmatch(str(row[1]))
                    if match:add(fact(row[0],*match.groups()))
            for k,x in v.items():
                if k not in ('image_index','formula'):walk(x)
    walk(source)
    if artifact['format']=='xlsx' and type(source)==dict:
        for sheet in source.get('sheets',[]):
            for row in sheet.get('rows',[]):
                if len(row)!=2 or type(row[0])!=str:continue
                v=row[1]
                if type(v)==dict:
                    if 'formula' in v:continue
                    v=v.get('value')
                if type(v) not in (str,int,float):continue
                match=VALUE.fullmatch(str(v))
                if match:add(fact(row[0],*match.groups()))
    return out


def resolve(documents,turn,index):
    doc=documents[turn];seen=set();current=turn;position=index
    for _ in range(40):
        if current in seen:break
        seen.add(current)
        entries=doc.get('file_bundle',[])
        if position>=len(entries):break
        item=entries[position]
        if item.get('generated_file') and item.get('state')=='succeeded':return item['generated_file'],current,position
        nxt=item.get('retry_turn');child=documents.get(nxt)
        if not child or child.get('file_retry')!={'turn':current,'file_index':position}:break
        current=nxt;position=0;doc=child
    return None,None,None


def describe(documents,turn):
    doc=documents.get(turn,{})
    if len(doc.get('file_bundle',[]))<2:return None,[]
    entries=[];artifacts=[];bylabel={}
    for index,_ in enumerate(doc['file_bundle'][:3]):
        file,source,file_index=resolve(documents,turn,index)
        name=f'GuDuu-{turn[:8]}-{index+1:02d}.'+(file['format'] if file else doc['file_bundle'][index]['format'])
        entries.append({'index':index,'name':name,'original_name':file['name'] if file else None,'ready':bool(file),'source_turn':source,'source_index':file_index})
        if file:
            artifacts.append((name,file))
            for label,values in facts(file).items():bylabel.setdefault(label,[]).append((name,values))
    checks=[]
    for label,rows in bylabel.items():
        if len(rows)<2:continue
        all_values=set().union(*(v for _,v in rows));units={unit for _,unit in all_values}
        state='ambiguous' if any(len(v)!=1 for _,v in rows) or len(units)>1 else 'matched' if len(all_values)==1 else 'conflict'
        if state=='matched' and len(rows)!=len(artifacts):state='missing'
        checks.append({'label':label,'state':state,'values':[{'file':name,'values':[' '.join(v) for v in sorted(values)][:8]} for name,values in rows]})
    scope='僅比對各檔案結構內容中相同標籤的明確數值及兩欄資料。公式結果、圖像、隱含語意和不同單位不自動判定一致。'
    status='conflict' if any(v['state']=='conflict' for v in checks) else 'review' if any(v['state'] in ('ambiguous','missing') for v in checks) or not checks or len(artifacts)!=len(entries) else 'matched'
    return {'name':f'GuDuu-{turn[:8]}.zip','entries':entries,'ready':len(artifacts),'total':len(entries),'status':status,'checks':checks[:30],'checks_truncated':len(checks)>30,'scope':scope},artifacts


def documents(api,c,actor,thread):
    return {r['id']:api.unseal(actor,r['id'],r['document']) for r in c.execute("SELECT id,document FROM turns WHERE actor=? AND thread=? AND status='succeeded' ORDER BY created,id LIMIT 41",(actor,thread))}


def download(api,actor,b):
    if set(b)!={'action','revision','thread','turn','fingerprint'} or any(type(b[k])!=str for k in ('thread','turn','fingerprint')):raise api.Rejected('INVALID_REQUEST')
    with api.database() as c:
        a=api.account(c,actor)
        if a['revision']!=b['revision'] or a['thread']!=b['thread']:raise api.Rejected('CHANGED',409)
        info,files=describe(documents(api,c,actor,a['thread']),b['turn'])
        if not info or not files:raise api.Rejected('FILE_UNAVAILABLE',404)
        if fingerprint(info,files)!=b['fingerprint']:raise api.Rejected('CHANGED',409)
        out=io.BytesIO();total=0
        with zipfile.ZipFile(out,'w',zipfile.ZIP_DEFLATED) as z:
            for name,f in files:
                raw=base64.b64decode(f['content'],validate=True)
                if len(raw)!=f['size'] or hashlib.sha256(raw).hexdigest()!=f['digest']:raise api.Rejected('FILE_UNAVAILABLE',409)
                total+=len(raw)
                if total>12000000:raise api.Rejected('FILE_PACKAGE_SIZE',409)
                z.writestr(name,raw)
            z.writestr('delivery-manifest.json',json.dumps(info,ensure_ascii=False,indent=2))
        raw=out.getvalue()
        if len(raw)>12500000:raise api.Rejected('FILE_PACKAGE_SIZE',409)
        result=api.snapshot(c,actor)
        result['package_download']={'turn':b['turn'],'thread':b['thread'],'fingerprint':b['fingerprint'],'name':info['name'],'size':len(raw),'digest':hashlib.sha256(raw).hexdigest(),'content':base64.b64encode(raw).decode('ascii')}
    if api.identify()!=actor:raise api.Rejected('LOGIN_REQUIRED',401)
    return result


def fingerprint(info,files):
    return hashlib.sha256(json.dumps({'info':info,'digests':[f['digest'] for _,f in files]},sort_keys=True,ensure_ascii=False).encode()).hexdigest()


def decorate(items,docs):
    successful={v['id']:docs[v['id']] for v in items if v['status']=='succeeded'}
    for item in items:
        if item['status']!='succeeded':continue
        info,files=describe(successful,item['id'])
        if info:item['file_package']={**info,'fingerprint':fingerprint(info,files)}
