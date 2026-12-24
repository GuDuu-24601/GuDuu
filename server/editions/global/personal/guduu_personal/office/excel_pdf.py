# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Prepare a private print copy of generated XLSX, retaining cached values and charts."""
import io
import math
import posixpath
import re
import unicodedata
import zipfile
import xml.etree.ElementTree as ET
from guduu_personal.office.excel_document import S, el, xml
X = 'http://schemas.openxmlformats.org/drawingml/2006/spreadsheetDrawing'


def prepare(raw):
    with zipfile.ZipFile(io.BytesIO(raw)) as z:
        files = {n: z.read(n) for n in z.namelist()}
    styles=ET.fromstring(files['xl/styles.xml'])
    formats=styles.find('{'+S+'}cellXfs')
    if formats is None or not len(formats):raise ValueError('PDF_EXPORT_LAYOUT')
    for style in formats:
        alignment=style.find('{'+S+'}alignment')
        if alignment is None:alignment=el(style,'alignment')
        alignment.set('wrapText','1');alignment.set('vertical','top');style.set('applyAlignment','1')
    files['xl/styles.xml']=xml(styles)
    book = ET.fromstring(files['xl/workbook.xml'])
    relationship_ns='http://schemas.openxmlformats.org/officeDocument/2006/relationships'
    def related(part,identifier,kind):
        relpath=posixpath.join(posixpath.dirname(part),'_rels',posixpath.basename(part)+'.rels')
        relationships=ET.fromstring(files[relpath]);matches=[r for r in relationships if r.get('Id')==identifier]
        if len(matches)!=1:raise ValueError('PDF_EXPORT_LAYOUT')
        rel=matches[0];target=rel.get('Target','')
        if rel.get('TargetMode') or rel.get('Type')!=relationship_ns+'/'+kind or not target or '\\' in target or ':' in target:raise ValueError('PDF_EXPORT_LAYOUT')
        path=posixpath.normpath(target.lstrip('/') if target.startswith('/') else posixpath.join(posixpath.dirname(part),target))
        if not path.startswith('xl/') or path not in files:raise ValueError('PDF_EXPORT_LAYOUT')
        return path
    strings=[]
    if 'xl/sharedStrings.xml' in files:
        strings=[''.join(n.text or '' for n in item.iter('{'+S+'}t')) for item in ET.fromstring(files['xl/sharedStrings.xml'])]
    def cell_text(cell):
        value=cell.find('{'+S+'}v')
        if cell.get('t')=='s':
            try:return strings[int(value.text)] if int(value.text)>=0 else (_ for _ in ()).throw(ValueError())
            except (ValueError,TypeError,AttributeError,IndexError):raise ValueError('PDF_EXPORT_LAYOUT') from None
        texts=cell.findall('.//{'+S+'}t')
        return ''.join(t.text or '' for t in texts) if texts else (value.text or '' if value is not None else '')
    used_paths=set()
    sheets = book.findall('{'+S+'}sheets/{'+S+'}sheet')
    if not 1 <= len(sheets) <= 5:
        raise ValueError('PDF_EXPORT_LAYOUT')
    names = book.find('{'+S+'}definedNames')
    if names is None:
        names = ET.Element('{'+S+'}definedNames')
        book.insert(list(book).index(book.find('{'+S+'}sheets')) + 1, names)
    for old in list(names):
        if old.get('name') in ('_xlnm.Print_Area', '_xlnm.Print_Titles'):
            names.remove(old)
    visible = 0
    for i, sheet in enumerate(sheets, 1):
        if sheet.get('state','visible')!='visible':raise ValueError('PDF_EXPORT_LAYOUT')
        path=related('xl/workbook.xml',sheet.get('{'+relationship_ns+'}id'),'worksheet')
        if path in used_paths:raise ValueError('PDF_EXPORT_LAYOUT')
        used_paths.add(path)
        root = ET.fromstring(files[path])
        if root.find('{'+S+'}mergeCells') is not None:raise ValueError('PDF_EXPORT_LAYOUT')
        if any(n.get('hidden') in ('1','true') for n in root.iter()):raise ValueError('PDF_EXPORT_LAYOUT')
        rows = root.findall('{'+S+'}sheetData/{'+S+'}row')
        cells = root.findall('{'+S+'}sheetData/{'+S+'}row/{'+S+'}c')
        if len(rows) > 100:
            raise ValueError('PDF_EXPORT_LAYOUT')
        last_col = 0
        nonempty = False
        for cell in cells:
            if 's' not in cell.attrib:cell.set('s','0')
            match = re.fullmatch(r'([A-T])([1-9][0-9]{0,2})', cell.get('r', ''))
            if not match or int(match[2]) > 100:
                raise ValueError('PDF_EXPORT_LAYOUT')
            last_col = max(last_col, ord(match[1]) - 64)
            formula = cell.find('{'+S+'}f')
            value = cell.find('{'+S+'}v')
            if formula is not None:
                if value is None or not value.text or cell.get('t') == 'e':
                    raise ValueError('PDF_EXPORT_FORMULA')
                try:
                    if not math.isfinite(float(value.text)):raise ValueError()
                except ValueError:
                    raise ValueError('PDF_EXPORT_FORMULA') from None
                # Export the saved result; never recalculate or change the original workbook.
                cell.remove(formula)
            if cell.get('t') == 'e':raise ValueError('PDF_EXPORT_FORMULA')
            nonempty |= bool(cell_text(cell))
        drawing_ref=root.find('{'+S+'}drawing')
        drawing_path=related(path,drawing_ref.get('{'+relationship_ns+'}id'),'drawing') if drawing_ref is not None else None
        drawing = ET.fromstring(files[drawing_path]) if drawing_path else None
        if drawing is not None and any(n.tag!='{'+X+'}oneCellAnchor' for n in drawing):raise ValueError('PDF_EXPORT_LAYOUT')
        anchors = drawing.findall('{'+X+'}oneCellAnchor') if drawing is not None else []
        chart_width=0
        if anchors:
            cols=root.find('{'+S+'}cols')
            if cols is None or any(float(c.get('width','0'))!=22 for c in cols):raise ValueError('PDF_EXPORT_LAYOUT')
            for anchor in anchors:
                origin=anchor.find('{'+X+'}from');extent=anchor.find('{'+X+'}ext')
                if origin is None or extent is None or any(origin.findtext('{'+X+'}'+k)!='0' for k in ('col','colOff','rowOff')):raise ValueError('PDF_EXPORT_LAYOUT')
                chart_width=max(chart_width,int(extent.get('cx'))/12700)
        if not nonempty and not anchors:
            sheet.set('state', 'hidden')
            continue
        visible += 1
        # Generated sheets use 22-character columns, approximately 119.25 points.
        landscape = last_col > 4 or bool(anchors)
        available = 769 if landscape else 523
        width = max(last_col * 119.25, chart_width)
        scale = min(100, math.floor(available / max(width, 1) * 100))
        if scale < 70:raise ValueError('PDF_EXPORT_LAYOUT')
        last_row = max((int(row.get('r')) for row in rows), default=1)
        heights = {}
        for row in rows:
            lines = 1
            for cell in row:
                text=cell_text(cell)
                needed = sum(max(1, math.ceil(sum(2 if unicodedata.east_asian_width(c) in ('W','F') else 1 for c in line) / 18)) for line in text.split('\n'))
                lines = max(lines, needed)
            height = lines * 16 + 6
            if height > 300:raise ValueError('PDF_EXPORT_LAYOUT')
            heights[int(row.get('r'))] = height
            row.set('ht', str(height)); row.set('customHeight', '1')
        page_height = 503 if landscape else 749
        header = heights.get(1, 22)
        if any((header + h) * scale / 100 > page_height for number, h in heights.items() if number != 1):
            raise ValueError('PDF_EXPORT_LAYOUT')
        breaks = []
        for anchor in anchors:
            start = int(anchor.find('{'+X+'}from/{'+X+'}row').text)
            extent = anchor.find('{'+X+'}ext')
            if int(extent.get('cx')) / 12700 * scale / 100 > available or int(extent.get('cy')) / 12700 > 360:
                raise ValueError('PDF_EXPORT_LAYOUT')
            if (header + int(extent.get('cy')) / 12700 + 18) * scale / 100 > page_height:
                raise ValueError('PDF_EXPORT_LAYOUT')
            # A manual break inside a floating anchor can clip/repeat charts.
            # Accept only anchors fitting fully on the first page; larger layouts
            # require a dedicated pagination implementation, not silent clipping.
            if (sum(heights.get(n,18) for n in range(1,start+1))+int(extent.get('cy'))/12700+18)*scale/100>page_height:raise ValueError('PDF_EXPORT_LAYOUT')
            last_row = max(last_row, start + math.ceil(int(extent.get('cy')) / 12700 / 18) + 1)
        # Insert print elements before drawing, preserving worksheet XML ordering.
        for tag in ('printOptions','pageMargins','pageSetup','rowBreaks'):
            for old in root.findall('{'+S+'}'+tag):root.remove(old)
        pos = next((n for n, child in enumerate(root) if child.tag == '{'+S+'}drawing'), len(root))
        settings = ET.Element('settings')
        el(settings, 'printOptions', {'horizontalCentered':1})
        el(settings, 'pageMargins', {'left':0.5,'right':0.5,'top':0.5,'bottom':0.5,'header':0.2,'footer':0.2})
        el(settings, 'pageSetup', {'paperSize':9,'orientation':'landscape' if landscape else 'portrait','scale':scale,'useFirstPageNumber':0})
        if breaks:
            rb = el(settings, 'rowBreaks', {'count':len(breaks),'manualBreakCount':len(breaks)})
            for start in breaks:el(rb, 'brk', {'id':start,'min':0,'max':16383,'man':1})
        for child in settings:
            root.insert(pos, child);pos += 1
        # Extend the print area to include each complete native chart.
        columns = max(last_col, math.ceil(chart_width / 119.25) if anchors else 1)
        if anchors:
            # Empty columns beyond the table default to narrower widths in Calc.
            # Explicit print-copy widths keep the entire chart inside Print_Area.
            cols=root.find('{'+S+'}cols')
            if cols is None:
                cols=ET.Element('{'+S+'}cols');root.insert(list(root).index(root.find('{'+S+'}sheetData')),cols)
            el(cols,'col',{'min':last_col+1,'max':columns,'width':22,'customWidth':1}) if columns>last_col else None
        title = "'" + sheet.get('name').replace("'", "''") + "'!"
        el(names, 'definedName', {'name':'_xlnm.Print_Area','localSheetId':i-1}).text = title+'$A$1:$'+chr(64+columns)+'$'+str(last_row)
        el(names, 'definedName', {'name':'_xlnm.Print_Titles','localSheetId':i-1}).text = title+'$1:$1'
        files[path] = xml(root)
    if not visible:raise ValueError('PDF_EXPORT_LAYOUT')
    calc = book.find('{'+S+'}calcPr')
    if calc is not None:calc.attrib.update({'fullCalcOnLoad':'0','forceFullCalc':'0','calcMode':'manual'})
    files['xl/workbook.xml'] = xml(book)
    out = io.BytesIO()
    with zipfile.ZipFile(out, 'w', zipfile.ZIP_DEFLATED) as z:
        for name, content in files.items():z.writestr(name, content)
    return out.getvalue(), visible
