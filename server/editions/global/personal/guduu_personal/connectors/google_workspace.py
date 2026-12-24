# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Account-bound Drive and Calendar transports; writes require the shared journal."""
import hashlib
import json
import re
import uuid
from datetime import datetime
from urllib.parse import quote
from zoneinfo import ZoneInfo
from guduu_personal.privacy import privacy_http as httpx
from guduu_personal.connectors import google_connection as google

class Unavailable(Exception):pass
class Missing(Unavailable):pass

DRIVE='https://www.googleapis.com/drive/v3/'
UPLOAD='https://www.googleapis.com/upload/drive/v3/'
CALENDAR='https://www.googleapis.com/calendar/v3/'
FILE_FIELDS='id,name,mimeType,parents,trashed,md5Checksum,size,version,capabilities'
SCOPES={'calendar.read':google.CALENDAR_READ_SCOPE,'calendar.write':google.CALENDAR_WRITE_SCOPE,
        'drive.read':google.DRIVE_READ_SCOPE,'drive.write':google.DRIVE_WRITE_SCOPE}


def request(method,url,token,*,params=None,data=None,content=None,headers=None,media=False):
    allowed=bool(re.fullmatch(r'https://www\.googleapis\.com/(?:upload/)?drive/v3/files(?:/[A-Za-z0-9_-]+)?',url)
                 or re.fullmatch(r'https://www\.googleapis\.com/calendar/v3/(?:users/me/calendarList(?:/[^/?#]+)?|calendars/[^/?#]+/events(?:/[a-z0-9]+)?)',url))
    if not allowed or method not in ('GET','POST','PATCH','DELETE'):raise Unavailable('ENDPOINT')
    from guduu_personal.catalog import launch_policy
    service=('calendar' if '/calendar/' in url else 'drive')+('.read' if method=='GET' else '.write')
    if not launch_policy.allowed('connectors','google') or not launch_policy.allowed('services',service):raise Unavailable(launch_policy.ERROR)
    h={'Authorization':'Bearer '+token,**(headers or {})}
    try:
        with httpx.Client(timeout=15,follow_redirects=False,trust_env=False) as client:
            with client.stream(method,url,headers=h,params=params,json=data if content is None else None,content=content) as response:
                raw=bytearray()
                for part in response.iter_bytes():
                    raw.extend(part)
                    if len(raw)>1048576:raise Unavailable('RESPONSE_LIMIT')
                if response.status_code==404:raise Missing('NOT_FOUND')
                if response.status_code==412:raise Unavailable('RESOURCE_CHANGED')
                if response.status_code not in (200,201,204):raise Unavailable('PROVIDER_PERMISSION_OR_REQUEST_FAILED')
                if media:return raw.decode('utf-8')
                value=json.loads(raw) if raw else {}
                if type(value) is not dict:raise Unavailable('RESPONSE')
                if response.headers.get('etag'):value['_etag']=response.headers['etag']
                return value
    except (httpx.HTTPError,ValueError,UnicodeError):raise Unavailable('PROVIDER_UNAVAILABLE') from None


def identifier(value):
    if type(value) is not str or not re.fullmatch('[A-Za-z0-9_-]{1,200}',value):raise ValueError('INVALID_FILE_ID')
    return value


def calendar_id(value):
    if type(value) is not str or not 1<=len(value)<=300 or any(ord(c)<33 for c in value) or any(c in value for c in '/\\?#'):raise ValueError('INVALID_CALENDAR_ID')
    return quote(value,safe='')


def event_id(value):
    if type(value) is not str or not re.fullmatch('[a-v0-9]{5,1024}',value):raise ValueError('INVALID_EVENT_ID')
    return value


def binding(account,kind,write=False):
    g=account.get('google_connection',{});required={SCOPES[kind+'.read']}
    if write:required.add(SCOPES[kind+'.write'])
    if not required<=set(g.get('scopes',[])):return ''
    return google.binding(account)


def credentials(app,actor,kind,write=False,expected=None):
    token,generation=google.access(app,actor)
    with app.database() as c:
        account=app.account(c,actor);bound=binding(account,kind,write);subject=account.get('google_connection',{}).get('subject')
        if not bound or generation!=bound or expected is not None and bound!=expected or not subject:raise Unavailable('CONNECTION_OR_SCOPE_CHANGED')
    if app.identify()!=actor:raise app.Rejected('LOGIN_REQUIRED',401)
    return token,bound,subject


def text(payload,keys):
    if type(payload) is not dict or set(payload)!=keys:raise ValueError('INVALID_WRITE')
    value=payload.get('text')
    if type(value) is not str or not value.strip() or len(value)>10000 or '\x00' in value:raise ValueError('INVALID_TEXT')


def file(token,ident):return request('GET',DRIVE+'files/'+identifier(ident),token,params={'fields':FILE_FIELDS})
def event(token,calendar,ident):return request('GET',CALENDAR+'calendars/'+calendar_id(calendar)+'/events/'+event_id(ident),token)


def calendar_owned(token,calendar):
    value=request('GET',CALENDAR+'users/me/calendarList/'+calendar_id(calendar),token)
    if value.get('accessRole')!='owner' or value.get('deleted'):raise Unavailable('CALENDAR_OWNER_REQUIRED')
    return {k:value.get(k) for k in ('id','summary','timeZone','accessRole')}


def read(app,actor,service,ident='',query=''):
    token,bound,_=credentials(app,actor,service)
    if service=='drive':
        if ident:
            meta=file(token,ident)
            if meta.get('trashed') or not str(meta.get('mimeType','')).startswith('text/') or int(meta.get('size',0))>64000:raise Unavailable('TEXT_FILE_REQUIRED')
            value={'id':ident,'name':meta.get('name',''),'text':request('GET',DRIVE+'files/'+identifier(ident),token,params={'alt':'media'},media=True)}
            if len(value['text'].encode('utf-8'))>64000:raise Unavailable('TEXT_FILE_REQUIRED')
            after=file(token,ident)
            if after.get('version')!=meta.get('version') or after.get('trashed'):raise Unavailable('RESOURCE_CHANGED')
            result={'status':'ready','items':[value],'partial':False}
        else:
            # Query is a literal name filter; never interpolated into Drive syntax.
            params={'pageSize':20,'fields':'files('+FILE_FIELDS+'),nextPageToken','q':'trashed = false'}
            if query:params['q']+=" and name contains '"+query.replace('\\','\\\\').replace("'","\\'")+"'"
            value=request('GET',DRIVE+'files',token,params=params)
            result={'status':'ready','items':[{k:v.get(k) for k in ('id','name','mimeType','parents','size')} for v in value.get('files',[])],'partial':bool(value.get('nextPageToken'))}
    elif service=='calendar':
        if ident:
            value=event(token,'primary',ident);rows=[value];partial=False
        else:
            value=request('GET',CALENDAR+'calendars/primary/events',token,params={'maxResults':20,'singleEvents':'true','orderBy':'startTime','timeMin':datetime.now().astimezone().isoformat()});rows=value.get('items',[]);partial=bool(value.get('nextPageToken'))
        result={'status':'ready','items':[{k:v.get(k) for k in ('id','summary','description','start','end','status','htmlLink')} for v in rows],'partial':partial,'calendar':'primary'}
    else:raise ValueError('UNKNOWN_SERVICE')
    credentials(app,actor,service,expected=bound)
    return result


class CalendarWrite:
    OPERATION='calendar.create'
    MODE='create'
    @classmethod
    def validate(cls,p):
        keys={'calendar','text'}|({'event'} if cls.MODE!='create' else set())|({'title','start','end','timezone'} if cls.MODE!='delete' else set())
        text(p,keys);calendar_id(p['calendar'])
        if cls.MODE!='create':event_id(p['event'])
        if cls.MODE!='delete':
            if type(p['title']) is not str or not p['title'].strip() or len(p['title'])>300 or '\x00' in p['title']:raise ValueError('INVALID_TITLE')
            try:
                zone=ZoneInfo(p['timezone']);start=datetime.fromisoformat(p['start']);end=datetime.fromisoformat(p['end'])
                if start.tzinfo is None or end.tzinfo is None or end<=start or (end-start).total_seconds()>366*86400 or any(v.astimezone(zone).utcoffset()!=v.utcoffset() for v in (start,end)):raise ValueError()
            except (ValueError,TypeError,KeyError):raise ValueError('INVALID_EVENT_TIME') from None
        return dict(p)
    @staticmethod
    def binding(a):return binding(a,'calendar',True)
    @classmethod
    def preflight(cls,app,actor,p):
        p=cls.validate(p);token,bound,subject=credentials(app,actor,'calendar',True)
        preview={'calendar':calendar_owned(token,p['calendar']),'subject':subject,'payload':p}
        if cls.MODE!='create':
            old=event(token,p['calendar'],p['event'])
            if old.get('status')=='cancelled' or not old.get('etag'):raise Unavailable('EVENT_UNAVAILABLE')
            preview['before']={k:old.get(k) for k in ('id','etag','summary','description','start','end','attendees','recurrence')}
        credentials(app,actor,'calendar',True,bound)
        return preview,bound
    @classmethod
    def remote_id(cls,d):return d['payload'].get('event') or hashlib.sha256(d['nonce'].encode()).hexdigest()[:32]
    @classmethod
    def dispatch(cls,app,actor,d):
        preview,bound=cls.preflight(app,actor,d['payload'])
        if preview!=d['preview'] or bound!=d['binding']:raise Unavailable('RESOURCE_CHANGED')
        token,_,_=credentials(app,actor,'calendar',True,bound);p=d['payload'];ident=cls.remote_id(d)
        url=CALENDAR+'calendars/'+calendar_id(p['calendar'])+'/events';headers={}
        if cls.MODE!='create':url+='/'+ident;headers={'If-Match':preview['before']['etag']}
        body=None if cls.MODE=='delete' else {'summary':p['title'],'description':p['text'],'start':{'dateTime':p['start'],'timeZone':p['timezone']},'end':{'dateTime':p['end'],'timeZone':p['timezone']}}
        if cls.MODE=='create':body['id']=ident
        request({'create':'POST','update':'PATCH','delete':'DELETE'}[cls.MODE],url,token,params={'sendUpdates':'none'},data=body,headers=headers)
        return {'id':ident}
    @classmethod
    def readback(cls,app,actor,d):
        token,bound,subject=credentials(app,actor,'calendar',True,d['binding']);ident=cls.remote_id(d);p=d['payload']
        if subject!=d['preview']['subject']:return None
        try:v=event(token,p['calendar'],ident)
        except Missing:
            # A 404 cannot distinguish lost access from deletion. Require tombstone.
            return None
        credentials(app,actor,'calendar',True,bound)
        matches=v.get('id')==ident
        if cls.MODE=='delete':matches=matches and v.get('status')=='cancelled'
        else:
            try:matches=matches and v.get('status')!='cancelled' and v.get('summary')==p['title'] and v.get('description')==p['text'] and all(datetime.fromisoformat(v[k]['dateTime'].replace('Z','+00:00'))==datetime.fromisoformat(p[k]) for k in ('start','end'))
            except (KeyError,TypeError,ValueError):matches=False
        return {'provider':'google','calendar':p['calendar'],'event':ident,'verification':'event_tombstone' if cls.MODE=='delete' else 'exact_event_readback'} if matches else None

class CalendarUpdate(CalendarWrite):OPERATION='calendar.update';MODE='update'
class CalendarDelete(CalendarWrite):OPERATION='calendar.delete';MODE='delete'


class DriveWrite:
    OPERATION='drive.create_text'
    MODE='create'
    @classmethod
    def validate(cls,p):
        text(p,{'parent','name','text'} if cls.MODE=='create' else {'file','text'})
        if cls.MODE=='create':
            identifier(p['parent']);name=p['name']
            if type(name) is not str or not 1<=len(name)<=200 or any(c in name for c in '/\\\x00') or not name.lower().endswith(('.txt','.md','.csv','.json')):raise ValueError('INVALID_FILENAME')
        else:identifier(p['file'])
        return dict(p)
    @staticmethod
    def binding(a):return binding(a,'drive',True)
    @classmethod
    def preflight(cls,app,actor,p):
        p=cls.validate(p);token,bound,subject=credentials(app,actor,'drive',True)
        meta=file(token,p['parent'] if cls.MODE=='create' else p['file'])
        if meta.get('trashed'):raise Unavailable('RESOURCE_UNAVAILABLE')
        if cls.MODE=='create':
            if meta.get('mimeType')!='application/vnd.google-apps.folder' or meta.get('capabilities',{}).get('canAddChildren') is not True:raise Unavailable('FOLDER_WRITE_REQUIRED')
        elif meta.get('capabilities',{}).get('canEdit') is not True or not meta.get('_etag'):raise Unavailable('VERSIONED_WRITE_REQUIRED')
        if cls.MODE=='update' and not str(meta.get('mimeType','')).startswith('text/'):raise Unavailable('TEXT_FILE_REQUIRED')
        credentials(app,actor,'drive',True,bound)
        return {'subject':subject,'payload':p,'before':{k:meta.get(k) for k in ('id','name','mimeType','version','parents','md5Checksum','_etag','capabilities')}},bound
    @classmethod
    def reserve(cls,app,actor,d):
        if cls.MODE!='create':return {}
        token,_,_=credentials(app,actor,'drive',True,d['binding']);v=request('GET',DRIVE+'files/generateIds',token,params={'count':1,'space':'drive','type':'files'})
        return {'id':identifier(v['ids'][0])}
    @classmethod
    def dispatch(cls,app,actor,d):
        preview,bound=cls.preflight(app,actor,d['payload'])
        if preview!=d['preview'] or bound!=d['binding']:raise Unavailable('RESOURCE_CHANGED')
        token,_,_=credentials(app,actor,'drive',True,bound);p=d['payload'];ident=d['reserved']['id'] if cls.MODE=='create' else p['file']
        if cls.MODE=='trash':request('PATCH',DRIVE+'files/'+ident,token,data={'trashed':True},headers={'If-Match':preview['before']['_etag']})
        elif cls.MODE=='update':request('PATCH',UPLOAD+'files/'+ident,token,params={'uploadType':'media'},content=p['text'].encode(),headers={'Content-Type':'text/plain; charset=UTF-8','If-Match':preview['before']['_etag']})
        else:
            boundary='guduu_'+uuid.uuid4().hex;meta=json.dumps({'id':ident,'name':p['name'],'parents':[preview['before']['id']],'mimeType':'text/plain'})
            body=('--'+boundary+'\r\nContent-Type: application/json; charset=UTF-8\r\n\r\n'+meta+'\r\n--'+boundary+'\r\nContent-Type: text/plain; charset=UTF-8\r\n\r\n'+p['text']+'\r\n--'+boundary+'--\r\n').encode()
            request('POST',UPLOAD+'files',token,params={'uploadType':'multipart'},content=body,headers={'Content-Type':'multipart/related; boundary='+boundary})
        return {'id':ident}
    @classmethod
    def readback(cls,app,actor,d):
        token,bound,subject=credentials(app,actor,'drive',True,d['binding']);p=d['payload'];ident=d.get('reserved',{}).get('id') if cls.MODE=='create' else p['file']
        if not ident or subject!=d['preview']['subject']:return None
        v=file(token,ident);credentials(app,actor,'drive',True,bound)
        matches=v.get('id')==ident
        if cls.MODE=='trash':matches=matches and v.get('trashed') is True
        else:
            matches=matches and not v.get('trashed') and v.get('md5Checksum')==hashlib.md5(p['text'].encode(),usedforsecurity=False).hexdigest() and int(v.get('size',-1))==len(p['text'].encode())
            if cls.MODE=='create':matches=matches and v.get('name')==p['name'] and d['preview']['before']['id'] in v.get('parents',[])
        return {'provider':'google','file':ident,'version':v.get('version'),'verification':'trash_readback' if cls.MODE=='trash' else 'exact_content_hash_readback'} if matches else None

class DriveUpdate(DriveWrite):OPERATION='drive.update_text';MODE='update'
class DriveTrash(DriveWrite):OPERATION='drive.trash';MODE='trash'
ADAPTERS={c.OPERATION:c for c in (CalendarWrite,CalendarUpdate,CalendarDelete,DriveWrite,DriveUpdate,DriveTrash)}
