# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Bounded PDF generation skill. Embedded font, escaped text, no external resources."""
import io
import os
from xml.sax.saxutils import escape
from reportlab.lib import colors
from reportlab.lib.enums import TA_LEFT, TA_CENTER
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, PageBreak, Table, TableStyle, Image, KeepTogether
from reportlab.platypus.doctemplate import LayoutError
from guduu_personal.office.word_document import text

FONT='GuDuuNotoSC'
pdfmetrics.registerFont(TTFont(FONT,os.path.join(os.path.dirname(__file__),'..','..','pdf_assets','NotoSansSC-Regular.ttf')))

def build(content,files=None):
    from guduu_personal.office.presentation_document import uploaded_images, PresentationImageError
    images=uploaded_images(files);used=set();placements=0
    if type(content)!=dict or set(content)!={'title','blocks'}:raise ValueError('Invalid PDF')
    title=text(content['title'],200);blocks=content['blocks']
    if type(blocks)!=list or not 1<=len(blocks)<=80:raise ValueError('Invalid blocks')
    total=0;story=[]
    def paragraph(value,size=11,heading=False,limit=4000):
        nonlocal total
        text(value,limit);total+=len(value)
        if total>12000:raise ValueError('PDF too long')
        widths=pdfmetrics.getFont(FONT).face.charWidths
        if any(ord(c) not in widths for c in value if c not in '\r\n\t'):raise ValueError('Unsupported glyph')
        style=ParagraphStyle('body',fontName=FONT,fontSize=size,leading=size*1.55,spaceAfter=8,wordWrap='CJK',alignment=TA_LEFT,keepWithNext=heading,splitLongWords=True)
        return Paragraph(escape(value).replace('\n','<br/>').replace('\t','    '),style)
    story.append(paragraph(title,21,True))
    for block in blocks:
        if type(block)!=dict:raise ValueError('Invalid block')
        kind=block.get('type')
        if kind=='paragraph' and set(block)=={'type','text'}:story.append(paragraph(block['text']))
        elif kind=='heading' and set(block)=={'type','text','level'}:
            if type(block['level'])!=int or block['level'] not in (1,2,3):raise ValueError('Invalid heading')
            story.append(paragraph(block['text'],{1:16,2:14,3:12}[block['level']],True))
        elif kind=='list' and set(block)=={'type','items','ordered'}:
            if type(block['ordered'])!=bool or type(block['items'])!=list or not 1<=len(block['items'])<=30:raise ValueError('Invalid list')
            for index,item in enumerate(block['items'],1):
                text(item,1000);story.append(paragraph((str(index)+'. ' if block['ordered'] else '• ')+item))
        elif kind=='table' and set(block)=={'type','rows'}:
            rows=block['rows']
            if type(rows)!=list or not 1<=len(rows)<=30 or type(rows[0])!=list or not 1<=len(rows[0])<=6:raise ValueError('Invalid table')
            cols=len(rows[0])
            if any(type(row)!=list or len(row)!=cols for row in rows):raise ValueError('Invalid columns')
            values=[[paragraph(cell if cell!='' else ' ',10,False,1000) if cell!='' else Paragraph('',ParagraphStyle('empty',fontName=FONT)) for cell in row] for row in rows]
            table=Table(values,colWidths=[(A4[0]-108)/cols]*cols,repeatRows=1,hAlign='LEFT')
            table.setStyle(TableStyle([('BACKGROUND',(0,0),(-1,0),colors.HexColor('#E8EEF5')),('GRID',(0,0),(-1,-1),0.4,colors.HexColor('#CCCCCC')),('VALIGN',(0,0),(-1,-1),'TOP'),('LEFTPADDING',(0,0),(-1,-1),6),('RIGHTPADDING',(0,0),(-1,-1),6),('TOPPADDING',(0,0),(-1,-1),6),('BOTTOMPADDING',(0,0),(-1,-1),6)]))
            story.extend([table,Spacer(1,10)])
        elif kind=='image' and set(block)=={'type','image_index','caption'}:
            index=block['image_index']
            if type(index)!=int or not 1<=index<=len(images):raise PresentationImageError('PDF引用了尚未上傳的圖片，請檢查圖片編號。')
            placements+=1
            if placements>12:raise ValueError('Too many image placements')
            caption=block['caption'];parts=[]
            if caption!='':
                cap=paragraph(caption,10,False,300);cap.style.alignment=TA_CENTER
            raw,width,height=images[index-1];scale=min((A4[0]-120)/width,400/height)
            picture=Image(io.BytesIO(raw),width=width*scale,height=height*scale);picture.hAlign='CENTER'
            parts.append(picture)
            if caption!='':parts.extend([Spacer(1,6),cap])
            story.extend([KeepTogether(parts),Spacer(1,12)]);used.add(index)
        elif kind=='page_break' and set(block)=={'type'}:story.append(PageBreak())
        else:raise ValueError('Unsupported PDF block')
    if images and not used:raise PresentationImageError('PDF未使用上傳圖片，請指定插圖位置後重新生成。')
    def page(canvas,doc):
        if doc.page>40:raise ValueError('Too many pages')
        canvas.saveState();canvas.setFont(FONT,9);canvas.setFillColor(colors.HexColor('#666666'));canvas.drawCentredString(A4[0]/2,30,str(doc.page));canvas.restoreState()
    out=io.BytesIO()
    try:
        SimpleDocTemplate(out,pagesize=A4,rightMargin=54,leftMargin=54,topMargin=54,bottomMargin=54,title=title,author='',pageCompression=1).build(story,onFirstPage=page,onLaterPages=page)
    except LayoutError as exc:raise ValueError('Content cannot fit page') from exc
    data=out.getvalue()
    if len(data)>4000000:raise ValueError('PDF too large')
    return data

def prompt(files=None):
    from guduu_personal.office.word_document import prompt as word_prompt
    return word_prompt(files).replace('Word document','PDF document').replace('document.docx','document.pdf').replace('Captions and all text remain editable.','Captions and text remain selectable.')+' The PDF has selectable text, embedded Chinese font and page numbers. No signatures, OCR, complex templates or unsupported symbols. Keep table cells brief so rows fit on a page. Images preserve aspect ratio and stay with their captions; prefer concise captions.'

PROMPT=prompt()
