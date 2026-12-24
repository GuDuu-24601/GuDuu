# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Native bounded OOXML charts linked only to validated cells in their own sheet."""
import math
import re
import xml.etree.ElementTree as ET
S='http://schemas.openxmlformats.org/spreadsheetml/2006/main'
R='http://schemas.openxmlformats.org/officeDocument/2006/relationships'
C='http://schemas.openxmlformats.org/drawingml/2006/chart'
A='http://schemas.openxmlformats.org/drawingml/2006/main'
X='http://schemas.openxmlformats.org/drawingml/2006/spreadsheetDrawing'
P='http://schemas.openxmlformats.org/package/2006/relationships'
def node(parent,ns,name,attrs=None,value=None):
    e=ET.SubElement(parent,'{'+ns+'}'+name,{k:str(v) for k,v in (attrs or {}).items()});e.text=value;return e
def xml(root):return ET.tostring(root,encoding='utf-8',xml_declaration=True)

def attach(sheet,name,specs,number):
    from guduu_personal.office.excel_document import clean
    if type(specs)!=list or len(specs)>3:raise ValueError('At most three charts per sheet')
    if not specs:return sheet,{},[]
    root=ET.fromstring(sheet);cells={c.get('r'):c for c in root.findall('.//{'+S+'}c')}
    def refs(value):
        if type(value)!=str:raise ValueError('Invalid chart range')
        m=re.fullmatch(r'([A-T])([2-9]|[1-9][0-9]|100):\1([2-9]|[1-9][0-9]|100)',value)
        if not m:raise ValueError('Chart requires a single same-sheet data column')
        col,start,end=m.groups();start=int(start);end=int(end)
        if end<start or end-start>=30:raise ValueError('At most 30 chart categories')
        keys=[col+str(i) for i in range(start,end+1)]
        if any(k not in cells for k in keys):raise ValueError('Missing chart cell')
        return keys
    def val(key,numeric=False):
        cell=cells[key];kind=cell.get('t');v=cell.find('{'+S+'}v')
        if numeric:
            if kind in ('inlineStr','b') or v is None:raise ValueError('Chart series must contain numbers')
            value=float(v.text)
            if not math.isfinite(value):raise ValueError('Invalid chart value')
            return value
        if kind=='inlineStr':value=''.join(t.text or '' for t in cell.findall('.//{'+S+'}t'))
        elif v is not None:value=v.text
        else:raise ValueError('Missing category label')
        clean(value,80)
        if not value.strip():raise ValueError('Empty category label')
        return value
    def formula(keys):return "'"+name.replace("'","''")+"'!$"+keys[0][0]+'$'+keys[0][1:]+':$'+keys[-1][0]+'$'+keys[-1][1:]
    def cache(parent,keys,numeric):
        ref=node(parent,C,'numRef' if numeric else 'strRef');node(ref,C,'f',value=formula(keys));cache=node(ref,C,'numCache' if numeric else 'strCache')
        if numeric:node(cache,C,'formatCode',value='General')
        node(cache,C,'ptCount',{'val':len(keys)})
        for i,k in enumerate(keys):node(node(cache,C,'pt',{'idx':i}),C,'v',value=str(val(k,numeric)))
    drawing=ET.Element('{'+X+'}wsDr');rels=ET.Element('{'+P+'}Relationships');extra={};types=[]
    maxrow=max(int(k[1:]) for k in cells)
    for i,spec in enumerate(specs,1):
        if type(spec)!=dict or set(spec)!={'type','title','categories','series'}:raise ValueError('Invalid chart')
        kind=spec['type'];title=clean(spec['title'],100);series=spec['series'];categories=refs(spec['categories'])
        if kind not in ('bar','line','pie') or not title.strip() or type(series)!=list or not 1<=len(series)<=5:raise ValueError('Invalid chart type or series')
        if kind=='pie' and len(series)!=1:raise ValueError('Pie requires one series')
        cs=ET.Element('{'+C+'}chartSpace');node(cs,C,'lang',{'val':'zh-CN'});chart=node(cs,C,'chart')
        tx=node(node(chart,C,'title'),C,'tx');rich=node(tx,C,'rich');node(rich,A,'bodyPr');node(rich,A,'lstStyle');p=node(rich,A,'p');run=node(p,A,'r');node(run,A,'rPr',{'lang':'zh-CN'});node(run,A,'t',value=title)
        node(chart,C,'autoTitleDeleted',{'val':0});plot=node(chart,C,'plotArea');node(plot,C,'layout');graph=node(plot,C,{'bar':'barChart','line':'lineChart','pie':'pieChart'}[kind])
        if kind=='bar':node(graph,C,'barDir',{'val':'col'});node(graph,C,'grouping',{'val':'clustered'})
        if kind=='line':node(graph,C,'grouping',{'val':'standard'})
        node(graph,C,'varyColors',{'val':1 if kind=='pie' else 0})
        for j,ser in enumerate(series):
            if type(ser)!=dict or set(ser)!={'name','values'}:raise ValueError('Invalid chart series')
            title_series=clean(ser['name'],80);keys=refs(ser['values'])
            if not title_series.strip() or len(keys)!=len(categories) or [k[1:] for k in keys]!=[k[1:] for k in categories]:raise ValueError('Chart ranges must align')
            nums=[val(k,True) for k in keys]
            if kind=='pie' and (any(v<0 for v in nums) or sum(nums)<=0):raise ValueError('Pie needs nonnegative values with positive total')
            s=node(graph,C,'ser');node(s,C,'idx',{'val':j});node(s,C,'order',{'val':j});node(node(s,C,'tx'),C,'v',value=title_series)
            color=('2764A5','C35E24','287D5C','8151A0','B38614')[j%5]
            shape=node(s,C,'spPr');node(node(shape,A,'solidFill'),A,'srgbClr',{'val':color})
            node(node(node(shape,A,'ln',{'w':25400}),A,'solidFill'),A,'srgbClr',{'val':color})
            if kind=='pie':
                for point in range(len(categories)):
                    item=node(s,C,'dPt');node(item,C,'idx',{'val':point})
                    node(node(node(item,C,'spPr'),A,'solidFill'),A,'srgbClr',{'val':('2764A5','C35E24','287D5C','8151A0','B38614')[point%5]})
            cache(node(s,C,'cat'),categories,False);cache(node(s,C,'val'),keys,True)
            if kind=='line':node(s,C,'smooth',{'val':0})
        if kind!='pie':
            node(graph,C,'axId',{'val':1});node(graph,C,'axId',{'val':2})
            for tag,axis,cross,pos in [('catAx',1,2,'b'),('valAx',2,1,'l')]:
                ax=node(plot,C,tag);node(ax,C,'axId',{'val':axis});node(node(ax,C,'scaling'),C,'orientation',{'val':'minMax'});node(ax,C,'delete',{'val':0});node(ax,C,'axPos',{'val':pos})
                if tag=='valAx':node(ax,C,'majorGridlines');node(ax,C,'numFmt',{'formatCode':'General','sourceLinked':1})
                node(ax,C,'tickLblPos',{'val':'nextTo'});node(ax,C,'crossAx',{'val':cross});node(ax,C,'crosses',{'val':'autoZero'})
                if tag=='catAx':node(ax,C,'auto',{'val':1});node(ax,C,'lblAlgn',{'val':'ctr'});node(ax,C,'lblOffset',{'val':100})
                else:node(ax,C,'crossBetween',{'val':'between'})
        legend=node(chart,C,'legend');node(legend,C,'legendPos',{'val':'b'});node(legend,C,'layout');node(chart,C,'plotVisOnly',{'val':1});node(chart,C,'dispBlanksAs',{'val':'gap'})
        filename='chart'+str(number)+'_'+str(i)+'.xml';extra['xl/charts/'+filename]=xml(cs);types.append(('/xl/charts/'+filename,'application/vnd.openxmlformats-officedocument.drawingml.chart+xml'))
        anchor=node(drawing,X,'oneCellAnchor');origin=node(anchor,X,'from')
        for tag,value in [('col',0),('colOff',0),('row',maxrow+2+(i-1)*20),('rowOff',0)]:node(origin,X,tag,value=str(value))
        node(anchor,X,'ext',{'cx':6858000,'cy':4114800});frame=node(anchor,X,'graphicFrame',{'macro':''});nv=node(frame,X,'nvGraphicFramePr');node(nv,X,'cNvPr',{'id':i,'name':title});node(nv,X,'cNvGraphicFramePr');xf=node(frame,X,'xfrm');node(xf,A,'off',{'x':0,'y':0});node(xf,A,'ext',{'cx':0,'cy':0});data=node(node(frame,A,'graphic'),A,'graphicData',{'uri':C});node(data,C,'chart',{'{'+R+'}id':'rId'+str(i)});node(anchor,X,'clientData')
        node(rels,P,'Relationship',{'Id':'rId'+str(i),'Type':R+'/chart','Target':'../charts/'+filename})
    node(root,S,'drawing',{'{'+R+'}id':'drawing'})
    sr=ET.Element('{'+P+'}Relationships');node(sr,P,'Relationship',{'Id':'drawing','Type':R+'/drawing','Target':'../drawings/drawing'+str(number)+'.xml'})
    extra['xl/worksheets/_rels/sheet'+str(number)+'.xml.rels']=xml(sr);extra['xl/drawings/drawing'+str(number)+'.xml']=xml(drawing);extra['xl/drawings/_rels/drawing'+str(number)+'.xml.rels']=xml(rels);types.append(('/xl/drawings/drawing'+str(number)+'.xml','application/vnd.openxmlformats-officedocument.drawingml.drawing+xml'))
    return xml(root),extra,types
