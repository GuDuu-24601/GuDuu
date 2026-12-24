# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Read-only version metadata from trusted attachment provenance in one private thread."""
import json


def changes(before,after):
    rows=[];count=0
    def short(value):
        result=json.dumps(value,ensure_ascii=False,separators=(',',':'))
        return result[:200]+('…' if len(result)>200 else '')
    def walk(a,b,path,depth=0):
        nonlocal count
        if a==b:return
        if depth<8 and type(a)==type(b) and type(a)==dict:
            for key in sorted(set(a)|set(b)):
                if key not in a or key not in b:record(path+[key],a.get(key),b.get(key))
                else:walk(a[key],b[key],path+[key],depth+1)
        elif depth<8 and type(a)==type(b) and type(a)==list and len(a)==len(b):
            for i,(x,y) in enumerate(zip(a,b)):walk(x,y,path+[i+1],depth+1)
        else:record(path,a,b)
    def record(path,a,b):
        nonlocal count
        count+=1
        if len(rows)<12:rows.append({'path':' / '.join(str(v) for v in path),'before':short(a),'after':short(b)})
    walk(before,after,[])
    return {'count':count,'items':rows,'truncated':count>len(rows)}


def decorate(items,documents):
    registry={};groups={}
    for turn in items:
        if turn['status']!='succeeded':continue
        doc=documents[turn['id']]
        entries=[(None,turn,doc)]+[(i,item,doc.get('file_bundle',[])[i]) for i,item in enumerate(turn.get('file_bundle',[]))]
        for index,item,raw in entries:
            file=item.get('generated_file');original=raw.get('generated_file')
            if not file or not original:continue
            key=(turn['id'],index)
            sources={(v.get('source_turn'),v.get('source_file_index')) for v in doc.get('attachments',[]) if v.get('source_turn')}
            source=registry.get(next(iter(sources))) if len(sources)==1 else None
            if source and source['file']['format']!=file['format'] and not {source['file']['format'],file['format']}<= {'png','jpg'}:source=None
            root=source['root'] if source else key
            group=groups.setdefault(root,[])
            version={'number':len(group)+1,'latest':True,'original':not source,'source_available':bool(source),'requested_changes':doc.get('text','')[:4200] if source else '', 'comparison':None}
            if source:
                version['source']={'name':source['file']['name'],'number':source['version']['number'],'turn':source['turn'],'file_index':source['index']}
                if 'edit_source' in source['raw'] and 'edit_source' in original:
                    version['comparison']=changes(source['raw']['edit_source'],original['edit_source'])
            elif sources:
                version['original']=False
                version['requested_changes']=doc.get('text','')[:4200]
            file['version']=version
            entry={'root':root,'file':file,'raw':original,'version':version,'turn':turn['id'],'index':index}
            registry[key]=entry;group.append(entry)
            if len(group)>1:group[-2]['version']['latest']=False
            if item.get('exported_pdf'):
                item['exported_pdf']['version']={**version,'exported':True}
    # PDF exports share the version of their source; they are not another revision.
    for group in groups.values():
        for entry in group:
            turn=next(v for v in items if v['id']==entry['turn'])
            item=turn if entry['index'] is None else turn['file_bundle'][entry['index']]
            if item.get('exported_pdf'):item['exported_pdf']['version']={**entry['version'],'exported':True}
