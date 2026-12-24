# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Apply bounded cell/chart edits to an owned workbook; preserve untargeted structures."""
import copy,re
class RevisionError(ValueError):pass

def apply(source,changes):
    if type(changes)!=dict or set(changes)!={'cells','charts'}:raise RevisionError('修改內容格式不完整，未產生新檔案。')
    cells,charts=changes['cells'],changes['charts']
    if type(cells)!=list or type(charts)!=list or len(cells)>100 or len(charts)>15 or not (cells or charts):raise RevisionError('每次最多修改100個儲存格及15個圖表，且須包含實際修改。')
    workbook=copy.deepcopy(source);sheets={s['name']:s for s in workbook['sheets']};seen=set()
    for change in cells:
        if type(change)!=dict or set(change)!={'sheet','cell','value'} or type(change['sheet'])!=str or type(change['cell'])!=str:raise RevisionError('儲存格修改格式不完整。')
        sheet=sheets.get(change['sheet']);ref=change['cell']
        match=re.fullmatch(r'([A-T])([1-9][0-9]?|100)',ref)
        if sheet is None or not match:raise RevisionError('找不到要修改的工作表或儲存格。')
        row=int(match[2])-1;col=ord(match[1])-65;key=(change['sheet'],ref)
        if key in seen or row>=len(sheet['rows']) or col>=len(sheet['rows'][row]):raise RevisionError('修改位置重複或不存在；目前只支援既有儲存格。')
        seen.add(key);old=sheet['rows'][row][col];new=change['value']
        # Preserve number formatting unless explicitly supplied by the requested edit.
        if type(old)==dict and old.get('format'):
            if type(new)==dict:new=dict(new,format=new.get('format',old['format']))
            else:new={'value':new,'format':old['format']}
        sheet['rows'][row][col]=copy.deepcopy(new)
    seen=set()
    for change in charts:
        if type(change)!=dict or set(change)-{'sheet','index','title','type'} or not {'sheet','index'}<=set(change) or not ({'title','type'}&set(change)):raise RevisionError('圖表修改格式不完整。')
        if type(change['sheet'])!=str or type(change['index'])!=int:raise RevisionError('圖表位置無效。')
        sheet=sheets.get(change['sheet']);index=change['index']-1;key=(change['sheet'],index)
        if sheet is None or not 0<=index<len(sheet.get('charts',[])) or key in seen:raise RevisionError('找不到圖表或圖表修改重複。')
        seen.add(key);chart=sheet['charts'][index]
        if 'title' in change:
            if type(change['title'])!=str or not change['title'].strip() or len(change['title'])>100:raise RevisionError('圖表標題無效。')
            chart['title']=change['title']
        if 'type' in change:
            if change['type'] not in ('bar','line','pie'):raise RevisionError('目前只支援柱狀、折線和圓餅圖。')
            if change['type']=='pie' and len(chart['series'])!=1:raise RevisionError('多系列圖表不能直接改為圓餅圖；請保留單一系列後另行生成。')
            chart['type']=change['type']
    return workbook

PROMPT=(' Built-in Excel revision skill. The current owned source workbook is attached as JSON content. '
    'Return ONLY {"name":"revised.xlsx","content":{"cells":[],"charts":[]}}. '
    'Do NOT regenerate sheets or return a complete workbook: the server preserves all untargeted content. '
    'Cell edit: {"sheet":"exact existing sheet name","cell":"B2","value":200}. '
    'value may also be {"formula":"=B2*C2","format":"decimal"} or {"value":0.3,"format":"percent"}. '
    'Use only existing cells A1:T100. Existing number formats are retained unless an explicit format is included. '
    'Chart edit: {"sheet":"exact existing sheet name","index":1,"title":"New title","type":"line"}; title/type optional but at least one required. Index is one-based within that sheet. '
    'Allowed chart types: bar,line,pie. Preserve series and data references. Pie requires one series, nonnegative numeric data and positive total. '
    'At most 100 distinct cell edits, 15 distinct chart edits. Only edit targets explicitly requested by the user; preserve all other values, formulas, sheets and charts. '
    'Formulas allow only same-sheet arithmetic + - * / parentheses or one-range SUM/AVERAGE/MIN/MAX/COUNT. No external references, macros, code or nested functions. '
    'No adding/removing/renaming sheets, inserting/deleting rows or columns, adding/deleting charts, changing series/ranges, or format conversion this step. '
    'If the request cannot be expressed without losing content, return ONLY {"error":"Explain the unsupported change in the user language"}. '
    'Missing or ambiguous target: ask for clarification through this error, never guess. Do not claim success or invent a download link.')
