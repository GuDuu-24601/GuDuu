# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Encrypted account/thread-bound attachments. No public URLs or cross-scope lookup."""
import base64, hashlib, json, platform, re, subprocess, sys, tempfile, time
from pathlib import Path
MAX_BYTES=4*1024*1024
MAX_ATTACHMENTS=9

def install(c):
 c.execute('CREATE TABLE IF NOT EXISTS attachments(actor TEXT NOT NULL,id TEXT NOT NULL,thread TEXT NOT NULL,turn_id TEXT NOT NULL DEFAULT "",created REAL NOT NULL,document TEXT NOT NULL,PRIMARY KEY(actor,id))')

def metadata(doc):
 return dict(original_available=bool(doc.get('original')), **{k:doc[k] for k in ('id','name','kind','size','digest','characters','width','height','resized','source_turn','source_file_index','pdf_page','pdf_name','source_format','duration_seconds','has_audio','mime_type') if k in doc})

def drafts(api,c,actor,thread):
 install(c)
 return [metadata(api.unseal(actor,'attachment:'+r['id'],r['document'])) for r in c.execute('SELECT * FROM attachments WHERE actor=? AND thread=? AND turn_id="" ORDER BY created',(actor,thread))]

def selected(api,c,actor,thread,ids):
 install(c)
 if type(ids)!=list or len(ids)>MAX_ATTACHMENTS or any(type(i)!=str or not re.fullmatch('[a-f0-9]{32}',i) for i in ids) or len(set(ids))!=len(ids):raise api.Rejected('ATTACHMENT_INVALID')
 result=[]
 for i in ids:
  row=c.execute('SELECT document FROM attachments WHERE actor=? AND thread=? AND id=? AND turn_id=""',(actor,thread,i)).fetchone()
  if not row:raise api.Rejected('ATTACHMENT_CHANGED',409)
  result.append(api.unseal(actor,'attachment:'+i,row['document']))
 if sum(v.get('characters',0) for v in result)>(12000 if len(result)==1 and result[0].get('source_format') else 6000):raise api.Rejected('ATTACHMENT_LONG')
 return result

def check_edit_source(api,c,actor,thread,source_turn):
 if source_turn is None:return
 if type(source_turn)!=str or not re.fullmatch('[a-f0-9]{32}',source_turn):raise api.Rejected('IMAGE_SOURCE_UNAVAILABLE',404)
 row=c.execute('SELECT status FROM turns WHERE actor=? AND thread=? AND id=?',(actor,thread,source_turn)).fetchone()
 if not row or row['status']!='succeeded':raise api.Rejected('IMAGE_SOURCE_UNAVAILABLE',404)
 if drafts(api,c,actor,thread):raise api.Rejected('IMAGE_EDIT_DRAFT',409)
 if c.execute("SELECT 1 FROM turns WHERE actor=? AND status='pending'",(actor,)).fetchone():raise api.Rejected('IMAGE_EDIT_BUSY',409)

def handle(api,actor,b,*,source_turn=None,source_file_index=None,edit_source=None):
 if b.get('action')=='attachment_download':return download(api,actor,b)
 action=b.get('action');fields={'action','revision','thread','id'}|({'name','data'} if action=='attachment_upload' else set())
 if action=='attachment_upload' and ('pdf_page' in b or 'pdf_name' in b):fields|={'pdf_page','pdf_name'}
 if action not in ('attachment_upload','attachment_remove') or set(b)!=fields or type(b.get('id'))!=str or not re.fullmatch('[a-f0-9]{32}',b['id']):raise api.Rejected('ATTACHMENT_INVALID')
 with api.database() as c:
  a=api.account(c,actor);install(c)
  if a['revision']!=b['revision'] or a['thread']!=b['thread']:raise api.Rejected('CHANGED',409)
  check_edit_source(api,c,actor,a['thread'],source_turn)
  if action=='attachment_remove':
   c.execute('DELETE FROM attachments WHERE actor=? AND thread=? AND id=? AND turn_id=""',(actor,a['thread'],b['id']))
   return api.snapshot(c,actor)
  if len(drafts(api,c,actor,a['thread']))>=MAX_ATTACHMENTS:raise api.Rejected('ATTACHMENT_LIMIT')
  if c.execute('SELECT count(*) FROM attachments WHERE actor=?',(actor,)).fetchone()[0]>=200:raise api.Rejected('ATTACHMENT_LIMIT')
 name=b['name']
 if type(name)!=str or not 1<=len(name)<=160 or any(ord(v)<32 for v in name) or '/' in name or '\\' in name:raise api.Rejected('ATTACHMENT_INVALID')
 extension=Path(name).suffix.lower()
 kind='wav' if extension=='.wav' else 'video' if extension in ('.mp4','.mov','.m4v') else 'pptx' if extension=='.pptx' else 'docx' if extension=='.docx' else 'xlsx' if extension=='.xlsx' else 'pdf' if extension=='.pdf' else 'image' if extension in ('.png','.jpg','.jpeg','.webp') else 'text' if extension in ('.txt','.md','.csv','.json','.log') else None
 if 'pdf_page' in b and (kind!='image' or type(b['pdf_page'])!=int or not 1<=b['pdf_page']<=40 or type(b.get('pdf_name'))!=str or not 1<=len(b['pdf_name'])<=160 or any(ord(v)<32 for v in b['pdf_name'])):raise api.Rejected('ATTACHMENT_INVALID')
 if kind is None:raise api.Rejected('ATTACHMENT_TYPE')
 try:
  if type(b['data'])!=str or len(b['data'])>5600000:raise ValueError()
  raw=base64.b64decode(b['data'],validate=True)
  if not 0<len(raw)<=MAX_BYTES:raise ValueError()
 except Exception:raise api.Rejected('ATTACHMENT_SIZE') from None
 if edit_source is not None:
  if source_turn is None or edit_source.get('source_format') not in ('docx','xlsx','pptx') or edit_source.get('characters',12001)>12000:raise api.Rejected('FILE_EDIT_LONG')
  doc=dict(edit_source)
 else:
  try:
   from guduu_personal.privacy import privacy_boundary
   command = [sys.executable, str((Path(__file__).resolve().parents[2] / 'attachment_parser.py')), kind]
   if privacy_boundary.required():
    command.append('--deny-network')
   with tempfile.TemporaryDirectory(prefix='guduu-attachment-') as folder:
    # Linux workers confine the parser to system libraries and this empty folder.
    if platform.system()=='Linux':command+=['--isolate',folder]
    child=subprocess.run(command,input=raw,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,timeout=10,env={'PATH':'/usr/local/bin:/usr/bin:/bin'},check=True)
   doc=json.loads(child.stdout)
  except Exception:raise api.Rejected('ATTACHMENT_INVALID') from None
 if 'error' in doc:raise api.Rejected({'video_duration':'ATTACHMENT_VIDEO_DURATION','pptx_unsupported':'ATTACHMENT_PPTX_UNSUPPORTED','pptx_pages':'ATTACHMENT_PPTX_PAGES','pptx_empty':'ATTACHMENT_PPTX_EMPTY','docx_unsupported':'ATTACHMENT_DOCX_UNSUPPORTED','docx_revision':'ATTACHMENT_DOCX_REVISION','docx_empty':'ATTACHMENT_DOCX_EMPTY','xlsx_unsupported':'ATTACHMENT_XLSX_UNSUPPORTED','xlsx_limits':'ATTACHMENT_XLSX_LIMITS','xlsx_formula':'ATTACHMENT_XLSX_FORMULA','encrypted':'ATTACHMENT_ENCRYPTED','scan':'ATTACHMENT_SCAN','long':'ATTACHMENT_LONG','pages':'ATTACHMENT_PAGES'}.get(doc['error'],'ATTACHMENT_INVALID'))
 if 'pdf_page' in b:doc.update(pdf_page=b['pdf_page'],pdf_name=b['pdf_name'])
 doc.update(id=b['id'],name=name,size=len(raw),digest=hashlib.sha256(raw).hexdigest(),original=base64.b64encode(raw).decode('ascii'))
 if source_turn is not None:doc['source_turn']=source_turn
 if source_file_index is not None:doc['source_file_index']=source_file_index
 if api.identify()!=actor:raise api.Rejected('LOGIN_REQUIRED',401)
 with api.database() as c:
  a=api.account(c,actor)
  if a['revision']!=b['revision'] or a['thread']!=b['thread']:raise api.Rejected('CHANGED',409)
  check_edit_source(api,c,actor,a['thread'],source_turn)
  if len(drafts(api,c,actor,a['thread']))>=MAX_ATTACHMENTS or c.execute('SELECT count(*) FROM attachments WHERE actor=?',(actor,)).fetchone()[0]>=200:raise api.Rejected('ATTACHMENT_LIMIT')
  old=c.execute('SELECT document FROM attachments WHERE actor=? AND id=?',(actor,b['id'])).fetchone()
  if old:raise api.Rejected('ATTACHMENT_CHANGED',409)
  c.execute('INSERT INTO attachments VALUES (?,?,?,?,?,?)',(actor,b['id'],a['thread'],'',time.time(),api.seal(actor,'attachment:'+b['id'],doc)))
  return api.snapshot(c,actor)

def context(files):
 return [{k:v for k,v in file.items() if k in ('id','name','kind','text','pages','resized','width','height','pdf_page','pdf_name','source_format','duration_seconds','has_audio','mime_type')} for file in files]


def download(api,actor,b):
 """Read only the current owner's selected thread; never return another scope."""
 if set(b)!={'action','revision','thread','id'} or any(type(b.get(k))!=str or not re.fullmatch('[a-f0-9]{32}',b[k]) for k in ('thread','id')):raise api.Rejected('ATTACHMENT_INVALID')
 with api.database() as c:
  a=api.account(c,actor);install(c)
  if a['revision']!=b['revision'] or a['thread']!=b['thread']:raise api.Rejected('CHANGED',409)
  row=c.execute('SELECT document,turn_id FROM attachments WHERE actor=? AND thread=? AND id=?',(actor,b['thread'],b['id'])).fetchone()
  if not row:raise api.Rejected('FILE_UNAVAILABLE',404)
  if row['turn_id'] and not c.execute('SELECT 1 FROM turns WHERE actor=? AND thread=? AND id=?',(actor,b['thread'],row['turn_id'])).fetchone():raise api.Rejected('FILE_UNAVAILABLE',404)
  doc=api.unseal(actor,'attachment:'+b['id'],row['document']);name=doc['name'];rendition='original'
  try:
   if doc.get('original'):
    raw=base64.b64decode(doc['original'],validate=True)
    if len(raw)!=doc['size'] or hashlib.sha256(raw).hexdigest()!=doc['digest']:raise ValueError()
   elif doc.get('image','').startswith('data:image/jpeg;base64,'):
    raw=base64.b64decode(doc['image'].split(',',1)[1],validate=True);name=Path(name).stem+'.jpg';rendition='processed_image'
   else:
    text=doc.get('text') or '\n\n'.join(p.get('text','') for p in doc.get('pages',[]))
    if not text:raise ValueError()
    raw=text.encode('utf-8');name=name+'.txt';rendition='extracted_text'
   if not 0<len(raw)<=MAX_BYTES:raise ValueError()
  except (ValueError,TypeError,KeyError):raise api.Rejected('FILE_UNAVAILABLE',404) from None
  result=api.snapshot(c,actor)
  result['attachment_download']={'id':b['id'],'thread':b['thread'],'name':name,'size':len(raw),'digest':hashlib.sha256(raw).hexdigest(),'encoding':'base64','content':base64.b64encode(raw).decode('ascii'),'rendition':rendition}
 if api.identify()!=actor:raise api.Rejected('LOGIN_REQUIRED',401)
 return result

def resumed(api,c,actor,thread,turn,metadata_rows):
 result=[]
 for item in metadata_rows:
  row=c.execute('SELECT document FROM attachments WHERE actor=? AND thread=? AND turn_id=? AND id=?',(actor,thread,turn,item['id'])).fetchone()
  if not row:raise api.Rejected('ATTACHMENT_CHANGED',409)
  value=api.unseal(actor,'attachment:'+item['id'],row['document'])
  if value.get('digest')!=item.get('digest'):raise api.Rejected('ATTACHMENT_CHANGED',409)
  result.append(value)
 return result
