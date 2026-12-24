# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Private one-shot Office conversion; invoked with a scrubbed environment."""
import io
import json
import os
from pathlib import Path
import resource
import subprocess
import sys
import zipfile
import xml.etree.ElementTree as ET

resource.setrlimit(resource.RLIMIT_AS, (1536 * 1024 * 1024, 1536 * 1024 * 1024))
resource.setrlimit(resource.RLIMIT_CPU, (30, 30))
resource.setrlimit(resource.RLIMIT_FSIZE, (32 * 1024 * 1024, 32 * 1024 * 1024))
resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
os.umask(0o077)


def inspect_package(raw, depth=0):
    if depth > 1:
        raise ValueError('unsupported')
    with zipfile.ZipFile(io.BytesIO(raw)) as z:
        entries = z.infolist()
        if len(entries) > 500 or sum(i.file_size for i in entries) > 24 * 1024 * 1024:
            raise ValueError('limits')
        for item in entries:
            name = item.filename.lower()
            if item.flag_bits & 1 or name.endswith(('.bin', '.vba', '.exe')) or 'activex' in name:
                raise ValueError('unsupported')
            if name.endswith(('.xml', '.rels')):
                data = z.read(item)
                if b'<!DOCTYPE' in data.upper() or b'<!ENTITY' in data.upper():
                    raise ValueError('unsupported')
                root = ET.fromstring(data)
                if name.endswith('.rels') and any(e.get('TargetMode', '').lower() == 'external' or '://' in e.get('Target', '') for e in root):
                    raise ValueError('unsupported')
                if any(e.tag.rsplit('}', 1)[-1] in ('altChunk', 'object', 'OLEObject', 'instrText', 'fldSimple') for e in root.iter()):
                    raise ValueError('unsupported')
            if name.endswith('.xlsx'):
                inspect_package(z.read(item), depth + 1)


try:
    directory = Path(sys.argv[1])
    kind = sys.argv[2]
    if kind not in ('docx', 'pptx', 'xlsx'):
        raise ValueError('unsupported')
    source = directory / ('source.' + kind)
    raw = source.read_bytes()
    if not 0 < len(raw) <= 4000000:
        raise ValueError('limits')
    inspect_package(raw)
    visible_sheets = 0
    if kind == 'xlsx':
        from guduu_personal.office.excel_pdf import prepare
        printable, visible_sheets = prepare(raw)
        source.write_bytes(printable)
    profile = directory / 'profile'
    user = profile / 'user'
    user.mkdir(parents=True)
    (user / 'registrymodifications.xcu').write_text('''<?xml version="1.0" encoding="UTF-8"?>
<oor:items xmlns:oor="http://openoffice.org/2001/registry"><item oor:path="/org.openoffice.Office.Common/Security/Scripting"><prop oor:name="MacroSecurityLevel" oor:op="fuse"><value>3</value></prop></item></oor:items>''')
    filter_name = {'docx':'writer_pdf_Export', 'pptx':'impress_pdf_Export', 'xlsx':'calc_pdf_Export'}[kind]
    subprocess.run(['/usr/bin/libreoffice', '-env:UserInstallation=' + profile.as_uri(), '--headless', '--nologo', '--nodefault', '--norestore', '--convert-to', 'pdf:' + filter_name, '--outdir', str(directory), str(source)], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    output = directory / 'source.pdf'
    if not output.is_file() or not 0 < output.stat().st_size <= 4000000:
        raise ValueError('limits')
    from pypdf import PdfReader
    pdf = PdfReader(io.BytesIO(output.read_bytes()), strict=True)
    if pdf.is_encrypted or not 1 <= len(pdf.pages) <= 40:
        raise ValueError('pages')
    if kind == 'xlsx' and len(pdf.pages) < visible_sheets:
        raise ValueError('pages')
    if kind == 'pptx':
        with zipfile.ZipFile(io.BytesIO(raw)) as z:
            root = ET.fromstring(z.read('ppt/presentation.xml'))
            count = len(root.findall('./{*}sldIdLst/{*}sldId'))
        if len(pdf.pages) != count:
            raise ValueError('pages')
    print(json.dumps({'pages': len(pdf.pages)}))
except Exception as exc:
    code = str(exc) if str(exc) in ('PDF_EXPORT_LAYOUT','PDF_EXPORT_FORMULA') else 'PDF_EXPORT_FAILED'
    print(json.dumps({'error': code}))
    sys.exit(1)
