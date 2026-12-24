# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Resource-bounded child process; no network, credentials or document execution."""
import base64, io, json, resource, sys
resource.setrlimit(resource.RLIMIT_AS,(512*1024*1024,512*1024*1024))
resource.setrlimit(resource.RLIMIT_CPU,(6,6))
resource.setrlimit(resource.RLIMIT_CORE,(0,0))
args=sys.argv[2:];deny='--deny-network' in args[:1];args=args[1:] if deny else args
folder=args[1] if len(args)==2 and args[0]=='--isolate' else None
if args and folder is None:raise ValueError('INVALID_PARSER_MODE')
if folder is not None:
 # Load app-local readers first: isolation hides the application directory.
 local={'video':'video_attachment','pptx':'guduu_personal.office.presentation_reader','docx':'guduu_personal.office.word_reader','xlsx':'guduu_personal.office.excel_reader'}.get(sys.argv[1:2] and sys.argv[1])
 if local:__import__(local)
 import converter_sandbox
 try:
  converter_sandbox.isolate(folder)  # Filesystem restriction plus the network filter.
  deny=False
 except RuntimeError:
  # Unsupported kernel/platform keeps the previous rlimit-only behavior, except
  # where the node's privacy policy requires the network filter (fail closed below).
  pass
if deny:
 from converter_sandbox import deny_network
 deny_network()
raw=sys.stdin.buffer.read(4*1024*1024+1)
try:
 if not 0<len(raw)<=4*1024*1024:raise ValueError()
 kind=sys.argv[1];result={}
 if kind=='wav':
  import wave
  with wave.open(io.BytesIO(raw),'rb') as src:
   channels,sample_width,rate,count=src.getnchannels(),src.getsampwidth(),src.getframerate(),src.getnframes()
   if channels not in (1,2) or sample_width not in (1,2,3,4) or not 8000<=rate<=96000 or not 0<count<=30*rate:raise ValueError()
   pcm=src.readframes(count)
   if len(pcm)!=count*channels*sample_width:raise ValueError()
  output=io.BytesIO()
  with wave.open(output,'wb') as dst:
   dst.setparams((channels,sample_width,rate,count,'NONE','not compressed'))
   dst.writeframes(pcm)
  result={'kind':'audio','audio':'data:audio/wav;base64,'+base64.b64encode(output.getvalue()).decode(),
          'duration_seconds':count/rate,'has_audio':True,'mime_type':'audio/wav'}
 elif kind=='video':
  from video_attachment import read
  result=read(raw)
 elif kind=='pptx':
  from guduu_personal.office.presentation_reader import read
  result=read(raw)
 elif kind=='docx':
  from guduu_personal.office.word_reader import read
  result=read(raw)
 elif kind=='xlsx':
  from guduu_personal.office.excel_reader import read
  result=read(raw)
 elif kind=='pdf':
  from pypdf import PdfReader
  if not raw.startswith(b'%PDF-'):raise ValueError()
  pdf=PdfReader(io.BytesIO(raw),strict=True)
  if pdf.is_encrypted:raise ValueError('encrypted')
  if len(pdf.pages)>40:raise ValueError('pages')
  pieces=[];used=0
  for i,p in enumerate(pdf.pages):
   text=p.extract_text() or ''
   if len(text)>6000-used:raise ValueError('long')
   pieces.append({'page':i+1,'text':text});used+=len(text)
  if not any(p['text'].strip() for p in pieces):raise ValueError('scan')
  result={'kind':'pdf','pages':pieces,'characters':used}
 elif kind=='image':
  from PIL import Image,ImageOps
  Image.MAX_IMAGE_PIXELS=16_000_000
  with Image.open(io.BytesIO(raw)) as image:
   if image.format not in ('PNG','JPEG','WEBP') or getattr(image,'n_frames',1)!=1 or image.width*image.height>16_000_000:raise ValueError()
   image=ImageOps.exif_transpose(image).convert('RGB');image.thumbnail((1536,1536))
   out=io.BytesIO();image.save(out,format='JPEG',quality=85)
   if len(out.getvalue())>1024*1024:raise ValueError('long')
   result={'kind':'image','image':'data:image/jpeg;base64,'+base64.b64encode(out.getvalue()).decode(),'width':image.width,'height':image.height,'resized':True}
 else:
  text=raw.decode('utf-8-sig')
  if '\x00' in text or len(text)>6000:raise ValueError('long')
  result={'kind':'text','text':text,'characters':len(text)}
 print(json.dumps(result,ensure_ascii=False))
except Exception as e:
 code=str(e) if isinstance(e,ValueError) and str(e) in ('video_duration','encrypted','pages','long','scan','xlsx_unsupported','xlsx_limits','xlsx_formula','docx_unsupported','docx_revision','docx_empty','pptx_unsupported','pptx_pages','pptx_empty') else 'invalid'
 print(json.dumps({'error':code}))
