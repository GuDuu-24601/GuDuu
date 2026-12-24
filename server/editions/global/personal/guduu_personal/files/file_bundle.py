# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Independent bounded artifacts from a single metered model response."""
import json
import re


def requested(text):
    counts = []
    aliases = {'word':'docx','docx':'docx','excel':'xlsx','xlsx':'xlsx','ppt':'pptx','pptx':'pptx','powerpoint':'pptx'}
    seen = set()
    for match in re.finditer(r'(?<![A-Za-z])(word|docx|excel|xlsx|pptx|ppt|powerpoint)(?![A-Za-z])', text, re.I):
        kind = aliases[match[1].lower()]
        if kind in seen:continue
        seen.add(kind)
        prefix = text[max(0,match.start()-16):match.start()]
        count = re.search(r'(第)?(\d+|一|二|\u4e24|兩|三|四|五|六|七|八|九|十)\s*(?:\u4e2a|個|份|本|張|\u5f20)?\s*$', prefix)
        n = 1
        # An ordinal labels one requested artifact; it is not a quantity.
        if count and not count[1]:
            n = int(count[2]) if count[2].isdigit() else {'一':1,'二':2,'兩':2,'兩':2,'三':3,'四':4,'五':5,'六':6,'七':7,'八':8,'九':9,'十':10}[count[2]]
        if not 1 <= n <= 3:raise ValueError('FILE_BUNDLE_LIMIT')
        counts.extend([kind]*n)
    total=re.search(r'(第)?(\d+|\u4e24|兩|二|三|四)\s*(?:\u4e2a|個|份)?\s*(?:文件|檔案|files)',text,re.I)
    if total and not total[1] and counts:
        n=int(total[2]) if total[2].isdigit() else {'兩':2,'兩':2,'二':2,'三':3,'四':4}[total[2]]
        if not 1<=n<=3:raise ValueError('FILE_BUNDLE_LIMIT')
        if len(counts)==1:counts=counts*n
    if len(counts)>1 and re.search(r'(?<![A-Za-z])(pdf|txt|markdown|md|csv|json)(?![A-Za-z])',text,re.I):
        raise ValueError('FILE_BUNDLE_FORMAT')
    if len(counts)>3:raise ValueError('FILE_BUNDLE_LIMIT')
    return 'bundle:'+','.join(counts) if len(counts)>1 else None


def prompt(kind, files):
    from guduu_personal.files.generated_files import prompt as single
    formats = kind.split(':',1)[1].split(',')
    schemas = '\n'.join('File '+str(i+1)+' ('+fmt+'): '+single(fmt,files) for i,fmt in enumerate(formats))
    return (' MULTI-FILE DELIVERY. Generate exactly '+str(len(formats))+' requested files, in this format order: '+','.join(formats)+'. '
        'The following single-file skills define each content schema only. '+schemas+
        '\nOVERRIDE OUTPUT ENVELOPE: return newline-delimited JSON, ONE complete JSON object per physical line, '
        'not an array or Markdown. Each line is {"index":1,"name":"report.docx","content":...} or {"index":1,"error":"Reason in user language"}. '
        'Indices are one-based. Escape all newlines inside strings. Finish each file before starting the next. '
        'All files share one response budget; keep them bounded without silently omitting requested facts. '
        'If a file is too large, lacks inputs or cannot be completed, emit its error line and continue others. '
        'Do not claim any file saved. Server independently validates every file and retains successes; no tools or external sending.')


def render(reply, kind, files):
    from guduu_personal.files.generated_files import strict_json, render as single
    formats = kind.split(':',1)[1].split(',')
    values = {};duplicates=set()
    for line in reply.splitlines()[:12]:
        try:
            value = strict_json(line)
            if type(value)!=dict or type(value.get('index'))!=int or not 1<=value['index']<=len(formats):continue
            index=value.pop('index')-1
            if index in values:duplicates.add(index)
            else:values[index]=value
        except (ValueError,TypeError):continue
    results=[]
    for index,fmt in enumerate(formats):
        message='未完成：未收到完整檔案內容，請單獨重新要求這一份。';artifact=None
        if index in values and index not in duplicates:
            try:message,artifact=single(json.dumps(values[index],ensure_ascii=False),fmt,files)
            except Exception:message='未完成：此檔案未通過格式或內容檢查，請單獨重新要求。'
        results.append({'format':fmt,'state':'succeeded' if artifact else 'failed','message':message,'generated_file':artifact})
    success=sum(r['state']=='succeeded' for r in results)
    return f'已產生 {success}/{len(results)} 份檔案。'+(' 成功檔案已保留；未完成項目請見下方，未自動重試。' if success<len(results) else ''),results


def projection(doc,status):
    if status!='succeeded':return []
    from guduu_personal.files.generated_files import projection as single
    from guduu_personal.office.office_pdf import projection as pdf
    return [{'retried':bool(entry.get('retry_turn')),'format':entry['format'],'state':entry['state'],'message':entry['message'],'generated_file':single(entry,'succeeded'),'exported_pdf':pdf(entry,'succeeded')} for entry in doc.get('file_bundle',[])[:3]]


def selected(doc,body):
    if 'file_index' not in body:return doc
    index=body['file_index']
    if type(index)!=int or not 0<=index<3 or index>=len(doc.get('file_bundle',[])):return {}
    return doc['file_bundle'][index]


def refresh_retries(api,c,actor,thread,doc):
    # A timed-out/interrupted attempt does not permanently disable manual retry.
    for entry in doc.get('file_bundle',[]):
        identity=entry.get('retry_turn')
        if not identity:continue
        row=c.execute('SELECT status FROM turns WHERE actor=? AND thread=? AND id=?',(actor,thread,identity)).fetchone()
        if not row or row['status'] not in ('pending','budget_paused','succeeded'):entry.pop('retry_turn',None)
    return doc
