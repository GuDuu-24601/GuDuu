# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
import io,unittest,zipfile
import xml.etree.ElementTree as ET
from guduu_personal.office import excel_document; from guduu_personal.office import excel_pdf
S=excel_document.S
R='http://schemas.openxmlformats.org/officeDocument/2006/relationships'

def unpack(raw):
    with zipfile.ZipFile(io.BytesIO(raw)) as z:return {n:z.read(n) for n in z.namelist()}
def pack(files):
    out=io.BytesIO()
    with zipfile.ZipFile(out,'w',zipfile.ZIP_DEFLATED) as z:
        for n,b in files.items():z.writestr(n,b)
    return out.getvalue()
def fixture():return excel_document.build({'sheets':[{'name':'First','rows':[['Name','Amount'],['Budget',20]]},{'name':'Second','rows':[['Deadline Friday']]}]})

def renamed_shared_fixture():
    files=unpack(fixture());rels=ET.fromstring(files['xl/_rels/workbook.xml.rels'])
    for r in rels:
        if r.get('Target')=='worksheets/sheet1.xml':r.set('Target','worksheets/renamed.xml')
    files['xl/_rels/workbook.xml.rels']=ET.tostring(rels)
    files['xl/worksheets/renamed.xml']=files.pop('xl/worksheets/sheet1.xml')
    files['[Content_Types].xml']=files['[Content_Types].xml'].replace(b'/xl/worksheets/sheet1.xml',b'/xl/worksheets/renamed.xml')
    book=ET.fromstring(files['xl/workbook.xml']);sheets=book.find('{'+S+'}sheets');first=sheets[0];sheets.remove(first);sheets.append(first);files['xl/workbook.xml']=ET.tostring(book)
    sheet=ET.fromstring(files['xl/worksheets/renamed.xml']);cell=sheet.find('.//{'+S+'}c');cell.clear();cell.set('r','A1');cell.set('t','s');ET.SubElement(cell,'{'+S+'}v').text='0'
    files['xl/worksheets/renamed.xml']=ET.tostring(sheet)
    files['xl/sharedStrings.xml']=('<sst xmlns="'+S+'"><si><t>Long shared string must remain readable across several wrapped lines</t></si></sst>').encode()
    rels=ET.fromstring(files['xl/_rels/workbook.xml.rels']);ET.SubElement(rels,'{http://schemas.openxmlformats.org/package/2006/relationships}Relationship',{'Id':'shared','Type':R+'/sharedStrings','Target':'sharedStrings.xml'});files['xl/_rels/workbook.xml.rels']=ET.tostring(rels)
    types=ET.fromstring(files['[Content_Types].xml']);ET.SubElement(types,'{http://schemas.openxmlformats.org/package/2006/content-types}Override',{'PartName':'/xl/sharedStrings.xml','ContentType':'application/vnd.openxmlformats-officedocument.spreadsheetml.sharedStrings+xml'});files['[Content_Types].xml']=ET.tostring(types)
    return pack(files)

class ComplexOfficeTests(unittest.TestCase):
    def test_relationship_order_and_shared_string_height(self):
        output,count=excel_pdf.prepare(renamed_shared_fixture());self.assertEqual(count,2);files=unpack(output)
        row=ET.fromstring(files['xl/worksheets/renamed.xml']).find('.//{'+S+'}row');self.assertGreater(float(row.get('ht')),22)
        self.assertEqual(row[0].get('s'),'0')
        self.assertTrue(all(s.find('{'+S+'}alignment').get('wrapText')=='1' for s in ET.fromstring(files['xl/styles.xml']).find('{'+S+'}cellXfs')))
        book=ET.fromstring(files['xl/workbook.xml']);names=book.findall('{'+S+'}definedNames/{'+S+'}definedName')
        self.assertTrue(any(n.get('localSheetId')=='1' and n.text.startswith("'First'!") for n in names))
    def test_hidden_rows_sheets_and_merges_fail_explicitly(self):
        for variant in ('sheet','row','merge'):
            files=unpack(fixture())
            if variant=='sheet':
                book=ET.fromstring(files['xl/workbook.xml']);book.find('{'+S+'}sheets')[0].set('state','hidden');files['xl/workbook.xml']=ET.tostring(book)
            else:
                sheet=ET.fromstring(files['xl/worksheets/sheet1.xml'])
                if variant=='row':sheet.find('.//{'+S+'}row').set('hidden','1')
                else:ET.SubElement(sheet,'{'+S+'}mergeCells')
                files['xl/worksheets/sheet1.xml']=ET.tostring(sheet)
            with self.subTest(variant=variant),self.assertRaisesRegex(ValueError,'PDF_EXPORT_LAYOUT'):excel_pdf.prepare(pack(files))
    def test_external_and_missing_relationships_rejected(self):
        for target in ('../../outside.xml','https://blocked.invalid','worksheets/missing.xml'):
            files=unpack(fixture());rels=ET.fromstring(files['xl/_rels/workbook.xml.rels']);rels[0].set('Target',target);files['xl/_rels/workbook.xml.rels']=ET.tostring(rels)
            with self.subTest(target=target),self.assertRaises(ValueError):excel_pdf.prepare(pack(files))

    def test_theme_free_charts_have_visible_paint_and_full_print_width(self):
        from guduu_personal.office import office_package
        for kind in ('bar','line','pie'):
            raw=excel_document.build({'sheets':[{'name':'Chart','rows':[['Label','Value'],['First',8],['Second',12]],'charts':[{'type':kind,'title':'Test','categories':'A2:A3','series':[{'name':'Value','values':'B2:B3'}]}]}]})
            files=unpack(raw);chart=ET.fromstring(files['xl/charts/chart1_1.xml']);C='http://schemas.openxmlformats.org/drawingml/2006/chart'
            series=chart.find('.//{'+C+'}ser');self.assertIsNotNone(series.find('{'+C+'}spPr'))
            # Legacy theme-free generated charts receive a private print-only fix.
            series.remove(series.find('{'+C+'}spPr'));files['xl/charts/chart1_1.xml']=ET.tostring(chart)
            repaired=unpack(office_package.printable(pack(files),'xlsx'))
            self.assertIsNotNone(ET.fromstring(repaired['xl/charts/chart1_1.xml']).find('.//{'+C+'}ser/{'+C+'}spPr'))
            printed,_=excel_pdf.prepare(pack(repaired));sheet=ET.fromstring(unpack(printed)['xl/worksheets/sheet1.xml'])
            self.assertTrue(any(c.get('max')=='5' and c.get('width')=='22' for c in sheet.find('{'+S+'}cols')))
