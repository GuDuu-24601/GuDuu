# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Bounded XLSX skill: typed data and allowlisted local formulas, no code execution."""
import ast
import datetime
import io
import math
import operator
import re
import zipfile
import xml.etree.ElementTree as ET
S='http://schemas.openxmlformats.org/spreadsheetml/2006/main'
R='http://schemas.openxmlformats.org/officeDocument/2006/relationships'
ET.register_namespace('',S);ET.register_namespace('r',R)
def el(parent,name,attrs=None):return ET.SubElement(parent,'{'+S+'}'+name,{k:str(v) for k,v in (attrs or {}).items()})
def xml(root):return ET.tostring(root,encoding='utf-8',xml_declaration=True)
def label(col):return chr(65+col)
def clean(v,limit=2000):
    if type(v)!=str or len(v)>limit or any(not(c in '\n\t\r' or 32<=ord(c)<=0xD7FF or 0xE000<=ord(c)<=0xFFFD or 0x10000<=ord(c)<=0x10FFFF) for c in v):raise ValueError('Invalid text')
    return v

def sheet_data(sheet):
    if type(sheet)!=dict or set(sheet) not in ({'name','rows'},{'name','rows','charts'}):raise ValueError('Invalid sheet')
    name=clean(sheet['name'],31)
    if not name.strip() or re.search(r'[\[\]:*?/\\]',name) or name.startswith("'") or name.endswith("'"):raise ValueError('Invalid sheet name')
    rows=sheet['rows']
    if type(rows)!=list or not 1<=len(rows)<=100:raise ValueError('Invalid rows')
    cells={};formats={'general':0,'integer':1,'decimal':2,'percent':3,'date':4}
    for ri,row in enumerate(rows,1):
        if type(row)!=list or not 1<=len(row)<=20:raise ValueError('Invalid columns')
        for ci,raw in enumerate(row):
            fmt='general';formula=None;value=raw
            if type(raw)==dict:
                if set(raw)-{'value','formula','format'} or ('value' in raw)==('formula' in raw):raise ValueError('Invalid cell')
                fmt=raw.get('format','general');value=raw.get('value');formula=raw.get('formula')
            if fmt not in formats:raise ValueError('Invalid format')
            if formula is not None:
                if type(formula)!=str or not re.fullmatch(r'=[A-Z0-9$+*/().,: \-]{1,200}',formula) or fmt=='date':raise ValueError('Unsupported formula')
                value=None
            elif fmt=='date':
                if type(value)!=str or not re.fullmatch(r'\d{4}-\d{2}-\d{2}',value):raise ValueError('Invalid date')
                day=datetime.date.fromisoformat(value)
                if day<datetime.date(1900,3,1):raise ValueError('Date out of range')
                value=(day-datetime.date(1899,12,30)).days
            elif type(value)==str:clean(value)
            elif value is not None and type(value) not in (int,float,bool):raise ValueError('Invalid value')
            if type(value) in (int,float) and (not math.isfinite(value) or abs(value)>1e15):raise ValueError('Number out of range')
            cells[label(ci)+str(ri)]={'value':value,'formula':formula,'style':formats[fmt]}
    cache={};visiting=set()
    def reference(key):
        key=key.replace('$','')
        if key not in cells:raise ValueError('Missing cell')
        return calculate(key)
    def numeric(v):
        if v is None:return 0
        if type(v) not in (int,float) or not math.isfinite(v):raise ValueError('Non-numeric reference')
        return v
    def expression(node):
        if isinstance(node,ast.Expression):return expression(node.body)
        if isinstance(node,ast.Constant) and type(node.value) in (int,float):return numeric(node.value)
        if isinstance(node,ast.Name) and re.fullmatch('[A-T][1-9][0-9]{0,2}',node.id):return numeric(reference(node.id))
        if isinstance(node,ast.UnaryOp) and type(node.op) in (ast.UAdd,ast.USub):return expression(node.operand)*(1 if isinstance(node.op,ast.UAdd) else -1)
        if isinstance(node,ast.BinOp) and type(node.op) in (ast.Add,ast.Sub,ast.Mult,ast.Div):return {ast.Add:operator.add,ast.Sub:operator.sub,ast.Mult:operator.mul,ast.Div:operator.truediv}[type(node.op)](expression(node.left),expression(node.right))
        raise ValueError('Unsupported formula')
    def formula_value(f):
        f=f[1:].replace('$','').replace(' ','')
        match=re.fullmatch(r'(SUM|AVERAGE|MIN|MAX|COUNT)\(([A-T])([1-9][0-9]{0,2}):([A-T])([1-9][0-9]{0,2})\)',f)
        if match:
            fn,c1,r1,c2,r2=match.groups();r1=int(r1);r2=int(r2)
            if r2<r1 or c2<c1 or r2>100:raise ValueError('Invalid range')
            values=[reference(chr(c)+str(r)) for r in range(r1,r2+1) for c in range(ord(c1),ord(c2)+1)]
            numbers=[v for v in values if type(v) in (int,float)]
            if fn=='COUNT':return len(numbers)
            if fn=='SUM':return sum(numbers)
            if not numbers:raise ValueError('Empty numeric range')
            return {'AVERAGE':lambda:sum(numbers)/len(numbers),'MIN':lambda:min(numbers),'MAX':lambda:max(numbers)}[fn]()
        return expression(ast.parse(f,mode='eval'))
    def calculate(key):
        if key in cache:return cache[key]
        if key in visiting or len(visiting)>50:raise ValueError('Circular/deep formula')
        visiting.add(key);cell=cells[key]
        value=formula_value(cell['formula']) if cell['formula'] is not None else cell['value']
        if type(value) in (int,float) and (not math.isfinite(value) or abs(value)>1e15):raise ValueError('Invalid result')
        visiting.remove(key);cache[key]=value;return value
    root=ET.Element('{'+S+'}worksheet');views=el(root,'sheetViews');view=el(views,'sheetView',{'workbookViewId':0});el(view,'pane',{'ySplit':1,'topLeftCell':'A2','activePane':'bottomLeft','state':'frozen'})
    el(root,'sheetFormatPr',{'defaultRowHeight':18});cols=el(root,'cols');el(cols,'col',{'min':1,'max':max(map(len,rows)),'width':22,'customWidth':1})
    data=el(root,'sheetData')
    for ri,row in enumerate(rows,1):
        row_el=el(data,'row',{'r':ri})
        for ci,_ in enumerate(row):
            key=label(ci)+str(ri);cell=cells[key];v=calculate(key);attrs={'r':key,'s':5 if ri==1 and not cell['formula'] else cell['style']}
            if cell['formula'] is not None:
                c=el(row_el,'c',attrs);el(c,'f').text=cell['formula'][1:];el(c,'v').text=str(v)
            elif type(v)==str:
                c=el(row_el,'c',dict(attrs,t='inlineStr'));t=el(el(c,'is'),'t');t.set('{http://www.w3.org/XML/1998/namespace}space','preserve');t.text=v
            elif v is not None:
                c=el(row_el,'c',dict(attrs,**({'t':'b'} if type(v)==bool else {})));el(c,'v').text=str(int(v)) if type(v)==bool else str(v)
            else:el(row_el,'c',attrs)
    el(root,'autoFilter',{'ref':'A1:'+label(max(map(len,rows))-1)+str(len(rows))})
    return name,xml(root)

def build(content):
    if type(content)!=dict or set(content)!={'sheets'} or type(content['sheets'])!=list or not 1<=len(content['sheets'])<=5:raise ValueError('Invalid workbook')
    parts=[sheet_data(s) for s in content['sheets']]
    if len({name.casefold() for name,_ in parts})!=len(parts):raise ValueError('Duplicate sheets')
    from guduu_personal.office.excel_charts import attach
    chart_files={};chart_types=[];updated=[]
    for i,((name,data),spec) in enumerate(zip(parts,content['sheets']),1):
        data,extra,types=attach(data,name,spec.get('charts',[]),i);chart_files.update(extra);chart_types.extend(types);updated.append((name,data))
    parts=updated
    workbook=ET.Element('{'+S+'}workbook');sheets=el(workbook,'sheets')
    for i,(name,_) in enumerate(parts,1):el(sheets,'sheet',{'name':name,'sheetId':i,'{'+R+'}id':'rId'+str(i)})
    el(workbook,'calcPr',{'calcId':191029,'fullCalcOnLoad':1,'forceFullCalc':1,'calcMode':'auto'})
    styles=ET.Element('{'+S+'}styleSheet');fonts=el(styles,'fonts',{'count':2})
    for bold in (False,True):
        font=el(fonts,'font');el(font,'sz',{'val':11});el(font,'name',{'val':'Calibri'})
        if bold:el(font,'b')
    fills=el(styles,'fills',{'count':3})
    for pat in ('none','gray125','solid'):
        p=el(el(fills,'fill'),'patternFill',{'patternType':pat})
        if pat=='solid':el(p,'fgColor',{'rgb':'FFE8EEF5'});el(p,'bgColor',{'indexed':64})
    borders=el(styles,'borders',{'count':1});border=el(borders,'border')
    for edge in ('left','right','top','bottom','diagonal'):el(border,edge)
    el(el(styles,'cellStyleXfs',{'count':1}),'xf',{'numFmtId':0,'fontId':0,'fillId':0,'borderId':0})
    xfs=el(styles,'cellXfs',{'count':6})
    for i,fmt in enumerate((0,1,2,10,14,0)):
        xf=el(xfs,'xf',{'numFmtId':fmt,'fontId':1 if i==5 else 0,'fillId':2 if i==5 else 0,'borderId':0,'xfId':0,'applyNumberFormat':1,'applyAlignment':1});el(xf,'alignment',{'vertical':'top','wrapText':1})
    el(el(styles,'cellStyles',{'count':1}),'cellStyle',{'name':'Normal','xfId':0,'builtinId':0})
    ns='http://schemas.openxmlformats.org/package/2006/relationships';rels=ET.Element('Relationships',{'xmlns':ns})
    for i,_ in enumerate(parts,1):ET.SubElement(rels,'Relationship',{'Id':'rId'+str(i),'Type':R+'/worksheet','Target':'worksheets/sheet'+str(i)+'.xml'})
    ET.SubElement(rels,'Relationship',{'Id':'styles','Type':R+'/styles','Target':'styles.xml'})
    ct=ET.Element('Types',{'xmlns':'http://schemas.openxmlformats.org/package/2006/content-types'})
    for ext,mime in [('rels','application/vnd.openxmlformats-package.relationships+xml'),('xml','application/xml')]:ET.SubElement(ct,'Default',{'Extension':ext,'ContentType':mime})
    for path,kind in [('workbook.xml','sheet.main'),('styles.xml','styles')]+[('worksheets/sheet'+str(i)+'.xml','worksheet') for i in range(1,len(parts)+1)]:ET.SubElement(ct,'Override',{'PartName':'/xl/'+path,'ContentType':'application/vnd.openxmlformats-officedocument.spreadsheetml.'+kind+'+xml'})
    for path,mime in chart_types:ET.SubElement(ct,'Override',{'PartName':path,'ContentType':mime})
    rootrel=ET.Element('Relationships',{'xmlns':ns});ET.SubElement(rootrel,'Relationship',{'Id':'rId1','Type':R+'/officeDocument','Target':'xl/workbook.xml'})
    output=io.BytesIO()
    with zipfile.ZipFile(output,'w',compression=zipfile.ZIP_DEFLATED) as z:
        for n,v in chart_files.items():z.writestr(n,v)
        for n,v in {'[Content_Types].xml':xml(ct),'_rels/.rels':xml(rootrel),'xl/workbook.xml':xml(workbook),'xl/_rels/workbook.xml.rels':xml(rels),'xl/styles.xml':xml(styles),**{'xl/worksheets/sheet'+str(i)+'.xml':v for i,(_,v) in enumerate(parts,1)}}.items():z.writestr(n,v)
    data=output.getvalue()
    if len(data)>100000:raise ValueError('Workbook too large')
    return data

PROMPT=(' Built-in spreadsheet generation skill v2. Return ONLY JSON {"name":"workbook.xlsx","content":{"sheets":[{"name":"Summary","rows":[["Item","Amount"],["Example",12]]}]}}. '
    'Use at most 5 sheets, 100 rows per sheet and 20 columns. The first row is always the header. Preserve real data and use concise descriptive sheet names. '
    'Cells are strings, finite numbers, booleans, null, or {"value":12.5,"format":"decimal"}. Formats: general, integer, decimal, percent, date (ISO YYYY-MM-DD). '
    'Use {"formula":"=B2*C2","format":"decimal"} for calculations. Supported formulas ONLY arithmetic + - * / and parentheses with same-sheet cell references, or SUM/AVERAGE/MIN/MAX/COUNT over one range, e.g. =SUM(B2:B5). '
    'Never use cross-sheet references, nested functions, external links, macros or unsupported formulas. Do not reference missing cells or create cycles. '
    'Keep the complete workbook within your response budget. Do not invent input data or silently replace requested unsupported calculations. '
    'If essential information or an unsupported function is needed, return ONLY {"error":"Explain what is missing in the user language"}. '
    'Do not claim a file is saved or invent download links; the server validates formulas, computes results and saves the file.')

PROMPT+=(' Each sheet may optionally have "charts":[{"type":"bar","title":"Sales","categories":"A2:A5","series":[{"name":"Revenue","values":"B2:B5"}]}]. '
    'Allowed types bar (vertical columns), line, pie. Charts are native editable objects below the data; references link to the same sheet cells and update in Excel. '
    'At most 3 charts per sheet, 5 series per chart, 30 categories; pie exactly one series with nonnegative values and positive total. '
    'Use same-sheet single-column ranges from row 2 onward; categories and values must span identical row numbers. Every referenced cell must exist; values must be numeric or supported calculated numeric cells. '
    'No URLs, external ranges, cross-sheet chart references, static chart images or invented values. Category labels max 80 characters, titles max 100. '
    'If requested chart or required numeric data is unsupported/missing, return the existing error object instead of fabricating a chart.')
