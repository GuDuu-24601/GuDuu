# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Account-local instruction skills. No external tools or shared writable library."""
import re, time, uuid
from guduu_personal.catalog import capability_reports
from guduu_personal.catalog import openmausbot_skills
from pathlib import Path

BUILTINS = {
 'amap': ('高德地圖', ['高德地圖連接']),
 'compare-options': ('選項比較', ['網頁搜尋', '私人檔案']),
 'feishu': ('飛書', ['飛書連接']),
 'inbox-triage': ('郵件整理', ['郵件連接']),
 'kuaidi100': ('快遞查詢', ['快遞100連接']),
 'meeting-prep': ('會議準備', ['日曆連接', '郵件連接', '私人檔案']),
 'phone-messages': ('手機訊息', ['手機操作（本輪未開放）']),
 'tencent-meeting': ('騰訊會議', ['騰訊會議連接']),
 'train-tickets': ('12306 火車票', ['12306連接']),
 'trip-plan': ('旅行規劃', ['網頁搜尋', '日曆連接', '私人檔案']),
 'weekly-review': ('每週回顧', ['日曆連接', '郵件連接', '私人檔案', '目標管理']),
}

def catalog(a):
    result=[]
    for key,(name,missing) in BUILTINS.items():
        # Deployment supplies unmodified upstream instruction files beside this module.
        path=Path(__file__).resolve().parents[2]/'skill_sources'/key/'SKILL.md'
        result.append(dict(id=key,name=name,description='內置技能，需要連接後使用。',content=path.read_text() if path.exists() else '',enabled=a.get('skill_enabled',{}).get(key,True),source='builtin',missing=missing,version=1))
    return result+openmausbot_skills.catalog(a)+capability_reports.catalog(a)+[dict(v,source='personal',missing=[]) for v in a.get('skills',[])]+a.get('github_skills',[])

def change(a):
    a['skills_revision']=a.get('skills_revision',0)+1
    a['revision']=uuid.uuid4().hex

def mutate(a,b):
    action=b['action']
    if action=='skill_save':
        if set(b)!={'action','revision','id','name','description','content','enabled'}:raise ValueError()
        if any(type(b[k])!=str for k in ('id','name','description','content')) or type(b['enabled'])!=bool:raise ValueError()
        name,description,content=(b[k].strip() for k in ('name','description','content'))
        if not 1<=len(name)<=48 or not 1<=len(description)<=200 or not 1<=len(content)<=8000:raise ValueError()
        items=a.setdefault('skills',[])
        old=next((v for v in items if v['id']==b['id']),None)
        if b['id'] and old is None:raise ValueError()
        if not old and len(items)>=30:raise ValueError()
        if any(v['name']==name and v is not old for v in items) or any(name==v[0] for v in BUILTINS.values()) or any(name==v[0] for v in capability_reports.SPECS.values()):raise ValueError()
        v=dict(id=old['id'] if old else 's-'+uuid.uuid4().hex[:16],name=name,description=description,content=content,enabled=b['enabled'],version=old['version']+1 if old else 1,updated=time.time())
        if old:items[items.index(old)]=v
        else:items.append(v)
        a.pop('skill_draft',None)
    elif action=='skill_toggle':
        if set(b)!={'action','revision','id','enabled'} or type(b['enabled'])!=bool or type(b['id'])!=str:raise ValueError()
        if b['id'] in BUILTINS or b['id'] in capability_reports.SPECS or b['id'] in openmausbot_skills.IDS:a.setdefault('skill_enabled',{})[b['id']]=b['enabled']
        else:
            v=next((v for v in a.get('skills',[])+a.get('github_skills',[]) if v['id']==b['id']),None)
            if v is None:raise ValueError()
            v['enabled']=b['enabled'];v['version']+=1
    elif action=='skill_remove':
        if set(b)!={'action','revision','id'} or type(b['id'])!=str:raise ValueError()
        found=False
        for key in ('skills','github_skills'):
            items=a.get(key,[])
            if any(v['id']==b['id'] for v in items):
                a[key]=[v for v in items if v['id']!=b['id']];found=True
        if not found:raise ValueError()
        a['skill_excluded']=list(dict.fromkeys(a.get('skill_excluded',[])+[b['id']]))[-100:]
    elif action=='skill_dismiss':
        if set(b)!={'action','revision'}:raise ValueError()
        a.pop('skill_draft',None)
    else:raise ValueError()
    change(a)

def selection(a,text):
    match=re.match(r'^/([^\s]+)(?:\s+|$)',text)
    report=capability_reports.requested(text)
    if not match and not report:return None,None
    v=next((v for v in catalog(a) if (report==v['id'] if report else match[1] in (v['id'],v['name']))),None)
    if v is None:return None,'找不到這個技能。請到設定 → 能力與連接 → 技能選擇。'
    if not v['enabled']:return None,'這個技能已停用，請在技能設定中啟用後再使用。'
    if v['missing']:return None,'「'+v['name']+'」尚未執行。缺少連接：'+'、'.join(v['missing'])+'。目前無法在此接通這些連接。'
    return v,None

def save_command(text):
    return bool(re.fullmatch(r'(?:請|\u8bf7)?(?:把|將|\u5c06)?(?:這次|\u8fd9次|剛才|\u521a才|這個|\u8fd9\u4e2a)?(?:方法|流程|回答)?(?:保存|儲存|存)(?:為|\u4e3a|成)技能[。！! ]*',text.strip()))

def draft(a,turn):
    if turn['status']!='succeeded' or not turn.get('reply'):raise ValueError()
    a['skill_draft']={'name':'','description':'','content':('任務：'+turn['text']+'\n\n可重用的方法（請先整理並移除私人資料）：\n'+turn['reply'])[:8000]}
    a['revision']=uuid.uuid4().hex
