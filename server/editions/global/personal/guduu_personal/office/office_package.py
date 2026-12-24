# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Drop inert PPTX printer settings before isolated conversion, never parse them."""
import io,re,zipfile
from xml.dom import minidom


def without_printer_settings(raw,kind):
    if kind!='pptx':return raw
    with zipfile.ZipFile(io.BytesIO(raw)) as source:
        entries=source.infolist()
        if len(entries)>500 or len({i.filename for i in entries})!=len(entries) or sum(i.file_size for i in entries)>24*1024*1024:raise ValueError('limits')
        removed={i.filename for i in entries if re.fullmatch(r'ppt/printerSettings/printerSettings[1-9][0-9]*\.bin',i.filename)}
        if not removed:return raw
        files={i.filename:source.read(i) for i in entries if i.filename not in removed}
    # Only the known presentation relationship is removed. Unknown binary parts
    # remain intact so the existing conservative package inspector rejects them.
    for name in ('ppt/_rels/presentation.xml.rels','[Content_Types].xml'):
        data=files[name]
        if b'<!DOCTYPE' in data.upper() or b'<!ENTITY' in data.upper():raise ValueError('unsupported')
        doc=minidom.parseString(data);root=doc.documentElement
        for child in list(root.childNodes):
            if child.nodeType!=child.ELEMENT_NODE:continue
            if name.endswith('.rels'):
                match=child.getAttribute('Type')=='http://schemas.openxmlformats.org/officeDocument/2006/relationships/printerSettings' and 'ppt/'+child.getAttribute('Target') in removed and not child.hasAttribute('TargetMode')
                if match:
                    # Unusual references inside presentation markup are refused.
                    marker=child.getAttribute('Id').encode()
                    if b'r:id="'+marker+b'"' in files['ppt/presentation.xml']:raise ValueError('unsupported')
            else:
                match=child.getAttribute('PartName').lstrip('/') in removed or (child.getAttribute('Extension')=='bin' and child.getAttribute('ContentType')=='application/vnd.openxmlformats-officedocument.presentationml.printerSettings')
            if match:root.removeChild(child)
        files[name]=doc.toxml(encoding='utf-8')
    result=io.BytesIO()
    with zipfile.ZipFile(result,'w',zipfile.ZIP_DEFLATED) as output:
        for name,data in files.items():output.writestr(name,data)
    return result.getvalue()


def printable(raw,kind):
    raw=without_printer_settings(raw,kind)
    if kind not in ('pptx','xlsx'):return raw
    # The fixed Linux image does not ship Microsoft's YaHei. LibreOffice's
    # implicit substitution produced broken Latin spacing; use its installed
    # CJK face explicitly in the private print copy, never mutate the input.
    result=io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(raw)) as source,zipfile.ZipFile(result,'w',zipfile.ZIP_DEFLATED) as output:
        entries=source.infolist()
        if len(entries)>500 or len({i.filename for i in entries})!=len(entries) or sum(i.file_size for i in entries)>24*1024*1024:raise ValueError('limits')
        for item in source.infolist():
            data=source.read(item)
            if kind=='xlsx' and item.filename.endswith('.xml'):
                if b'<!DOCTYPE' in data.upper() or b'<!ENTITY' in data.upper():raise ValueError('unsupported')
                doc=minidom.parseString(data)
                if any(e.localName=='legacyDrawing' for e in doc.getElementsByTagName('*')):raise ValueError('PDF_EXPORT_LAYOUT')
                # Theme-free generated charts need explicit paints: Calc otherwise
                # draws their series invisibly. Preserve existing styled series.
                if not any(i.filename.startswith('xl/theme/') for i in entries):
                    for index,series in enumerate(doc.getElementsByTagNameNS('http://schemas.openxmlformats.org/drawingml/2006/chart','ser')):
                        if any(e.localName=='spPr' for e in series.childNodes if e.nodeType==e.ELEMENT_NODE):continue
                        chart_ns='http://schemas.openxmlformats.org/drawingml/2006/chart'
                        draw_ns='http://schemas.openxmlformats.org/drawingml/2006/main'
                        shape=doc.createElementNS(chart_ns,'c:spPr');shape.setAttribute('xmlns:c',chart_ns);shape.setAttribute('xmlns:a',draw_ns)
                        color=('2764A5','C35E24','287D5C','8151A0','B38614')[index%5]
                        def fill(parent):
                            solid=doc.createElementNS(draw_ns,'a:solidFill');rgb=doc.createElementNS(draw_ns,'a:srgbClr');rgb.setAttribute('val',color);solid.appendChild(rgb);parent.appendChild(solid)
                        fill(shape);line=doc.createElementNS(draw_ns,'a:ln');line.setAttribute('w','25400');fill(line);shape.appendChild(line)
                        before=next((e for e in series.childNodes if e.nodeType==e.ELEMENT_NODE and e.localName not in ('idx','order','tx')),None)
                        series.insertBefore(shape,before)
                    data=doc.toxml(encoding='utf-8')
            if item.filename.endswith('.xml') and (b'Microsoft YaHei' in data or (kind=='xlsx' and b'Calibri' in data)):
                if b'<!DOCTYPE' in data.upper() or b'<!ENTITY' in data.upper():raise ValueError('unsupported')
                doc=minidom.parseString(data)
                for element in doc.getElementsByTagName('*'):
                    if element.localName in ('latin','ea','cs') and element.getAttribute('typeface')=='Microsoft YaHei':element.setAttribute('typeface','Noto Sans CJK SC')
                    if kind=='xlsx' and element.localName=='name' and element.getAttribute('val')=='Calibri':element.setAttribute('val','Liberation Sans')
                data=doc.toxml(encoding='utf-8')
            output.writestr(item.filename,data)
    return result.getvalue()
