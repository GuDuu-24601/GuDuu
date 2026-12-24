# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Run separately in the fixed Linux image; exercises real kernel restrictions."""
import base64
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
import zipfile
from PIL import Image,PngImagePlugin
from guduu_personal.privacy import privacy_media_review
from guduu_personal.office import office_pdf

class IsolationTests(unittest.TestCase):
    def test_actual_kernel_network_filesystem_and_exec_inheritance(self):
        with tempfile.TemporaryDirectory() as root:
            root=Path(root);work=root/'allowed';work.mkdir();secret=root/'outside';secret.write_text('synthetic')
            script='''import converter_sandbox,subprocess,sys,json
converter_sandbox.isolate(sys.argv[1])
probe="""import socket,sys,json,os
result={}
try:socket.socket();result['socket_blocked']=False
except PermissionError:result['socket_blocked']=True
try:open(sys.argv[1]).read();result['outside_blocked']=False
except PermissionError:result['outside_blocked']=True
try:os.truncate(sys.argv[1],0);result['truncate_blocked']=False
except PermissionError:result['truncate_blocked']=True
try:socket.socket(socket.AF_UNIX);result['unix_blocked']=False
except PermissionError:result['unix_blocked']=True
try:open('/app/skill_registry.json').read();result['other_app_file_blocked']=False
except PermissionError:result['other_app_file_blocked']=True
print(json.dumps(result))
"""
result=subprocess.run([sys.executable,'-c',probe,sys.argv[2]],capture_output=True,text=True,check=True)
print(result.stdout)
'''
            result=subprocess.run([sys.executable,'-c',script,str(work),str(secret)],capture_output=True,text=True,check=True)
            self.assertEqual(json.loads(result.stdout),{'socket_blocked':True,'outside_blocked':True,'truncate_blocked':True,'unix_blocked':True,'other_app_file_blocked':True})
    def test_protected_attachment_parser(self):
        result = subprocess.run([sys.executable, '/app/attachment_parser.py', 'text', '--deny-network'],
                                input=b'fixture', capture_output=True, check=True)
        self.assertEqual(json.loads(result.stdout)['text'], 'fixture')
        probe = 'import converter_sandbox,socket; converter_sandbox.deny_network(); socket.socket()'
        blocked = subprocess.run([sys.executable, '-c', probe], capture_output=True)
        self.assertNotEqual(blocked.returncode, 0)
        self.assertIn(b'PermissionError', blocked.stderr)

    def test_isolated_attachment_parser_reads_supported_kinds(self):
        # The same command attachments.py builds on Linux; app files are hidden after isolation.
        out=io.BytesIO();Image.new('RGB',(8,8),'white').save(out,format='PNG')
        docx=io.BytesIO()
        with zipfile.ZipFile(docx,'w') as archive:
            archive.writestr('[Content_Types].xml','<Types/>')
            archive.writestr('word/document.xml','<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body><w:p><w:r><w:t>fixture</w:t></w:r></w:p></w:body></w:document>')
        for kind,raw in (('text',b'fixture'),('image',out.getvalue()),('docx',docx.getvalue())):
            with tempfile.TemporaryDirectory() as folder:
                result=subprocess.run([sys.executable,'/app/attachment_parser.py',kind,'--deny-network','--isolate',folder],
                                      input=raw,capture_output=True,check=True)
            self.assertNotEqual(json.loads(result.stdout).get('error'),'invalid',kind)
    def test_actual_image_worker_preview(self):
        out=io.BytesIO();meta=PngImagePlugin.PngInfo();meta.add_text('private','synthetic metadata');Image.new('RGB',(32,24),'white').save(out,format='PNG',pnginfo=meta)
        preview=privacy_media_review.render(base64.b64encode(out.getvalue()).decode(),[[0,0,16,24]])
        with Image.open(io.BytesIO(base64.b64decode(preview['image']))) as image:
            self.assertEqual(image.info,{});self.assertEqual(image.getpixel((0,0)),(0,0,0));self.assertEqual(image.getpixel((31,23)),(255,255,255))
    def test_office_remains_blocked_without_qualified_ipc_isolation(self):
        from unittest.mock import patch
        with patch.dict(os.environ,{'GUDUU_REQUIRE_LOCAL_PRIVACY':'1'}),patch.object(office_pdf.subprocess,'Popen') as child:
            with self.assertRaisesRegex(RuntimeError,'PATH_UNSUPPORTED'):office_pdf.convert(b'fixture','docx')
        child.assert_not_called()

if __name__=='__main__':unittest.main()
