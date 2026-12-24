# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""One-shot container job. Only run via the fixed no-network operator launcher."""
import base64
import json
import hashlib
import io
import sys
from guduu_personal.office import office_pdf


def main():
    try:
        raw=sys.stdin.buffer.read(5_500_001)
        if len(raw)>5_500_000:raise ValueError()
        body=json.loads(raw)
        if type(body) is not dict or set(body)!={'format','data'} or body['format'] not in ('docx','xlsx','pptx'):raise ValueError()
        data=base64.b64decode(body['data'],validate=True)
        if not 0<len(data)<=4_000_000:raise ValueError()
        from guduu_personal.office.office_package import printable as prepare_print
        printable=prepare_print(data,body['format'])
        output=office_pdf.convert(printable,body['format'])
        from pypdf import PdfReader
        pdf=PdfReader(io.BytesIO(output),strict=True)
        text='\n\n'.join(page.extract_text() or '' for page in pdf.pages)
        if body['format']=='pptx':
            # PDF font positioning can split source words into individual chunks.
            # Use the bounded structural reader, retaining its explicit coverage
            # notice, rather than guessing away whitespace in user content.
            from guduu_personal.office.presentation_reader import read
            text=read(printable)['text']
        if not 0<len(text)<=12000:raise ValueError()
        print(json.dumps({'format':'pdf','data':base64.b64encode(output).decode(),'size':len(output),'digest':hashlib.sha256(output).hexdigest(),'pages':len(pdf.pages),'text':text}))
    except Exception:
        print(json.dumps({'error':'OFFICE_ISOLATED_JOB_FAILED'}));return 1
    return 0

if __name__=='__main__':raise SystemExit(main())
