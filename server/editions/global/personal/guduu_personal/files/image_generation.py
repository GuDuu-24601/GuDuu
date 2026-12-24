# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
from guduu_personal.accounts import dispatch_policy
from guduu_personal.execution import execution_replay
"""Personal text-to-image adapter. One paid attempt, private turn-bound artifact."""
import base64
import hashlib
import io
import re
import time
from guduu_personal.privacy import privacy_http as httpx
from PIL import Image

LIMIT=4000000

def composite_requested(text):
    return bool(re.search(r'合成|合併|合\u5e76|拼圖|拼\u56fe|拼接|組合|\u7ec4合|\b(?:combine|merge|composite|collage|blend)\b',text,re.I))

def edit_requested(text):
    return bool(re.search(r'修改|編輯|\u7f16\u8f91|調整|\u8c03整|修圖|修\u56fe|改成|改為|改\u4e3a|換成|\u6362成|更換|更\u6362|替換|替\u6362|去掉|移除|變成|\u53d8成|\b(?:edit|modify|replace|remove|change)\b',text,re.I))

# Without an attached image, "background" can describe an ordinary task.
# Treat it as a visual subject when it is the object of an edit request.
BACKGROUND_EDIT = re.compile(
    r'\b(?:edit|modify|replace|remove|change)\s+(?:(?:the|its|this|my)\s+)?'
    r'background\b(?=\s*(?:[.!?,;:]|$)|\s+(?:to|with|of|from|in|behind|colou?r)\b)'
    r'|(?:修改|編輯|\u7f16\u8f91|調整|\u8c03整|更換|更\u6362|替換|替\u6362|去掉|移除)(?:這個|\u8fd9\u4e2a|此|該|\u8be5)?背景'
    r'(?=$|[，。！？、\s]|為|\u4e3a|成|顏色|\u989c色)', re.I)


def requested(text,files=()):
    if composite_requested(text) and (any(f.get('kind')=='image' for f in files) or re.search(r'圖片|\u56fe片|圖像|\u56fe像|\u56fe[一二三123]|圖[一二三123]|[\u5f20張]\u56fe|[\u5f20張]圖|照片|\b(?:image|picture|photo)\b',text,re.I)):
        return 'jpg' if re.search(r'\bjpe?g\b',text,re.I) else 'png'
    if edit_requested(text) and (any(f.get('kind')=='image' for f in files) or re.search(r'圖片|\u56fe片|圖像|\u56fe像|照片|\b(?:image|picture|photo)\b',text,re.I) or BACKGROUND_EDIT.search(text)):
        return 'jpg' if re.search(r'\bjpe?g\b',text,re.I) else 'png'

    if re.search(r'(?:生成|製作|\u5236作|\u753b|畫|[\u7ed8繪]制|繪製).{0,40}(?:\u56fe片|圖片|\u56fe像|圖像|插\u753b|插畫|海\u62a5|海報|PNG|JPEG|JPG)|\b(?:generate|create|draw)\b.{0,60}\b(?:image|picture|illustration|poster|png|jpeg|jpg)\b',text,re.I):
        return 'jpg' if re.search(r'\bjpe?g\b',text,re.I) else 'png'
    if any(f.get('source_turn') and f.get('kind')=='image' for f in files):return 'jpg' if re.search(r'\bjpe?g\b',text,re.I) else 'png'
    return None

def prepare(api,actor,identity,files,text):
    if len(files)>3 or any(f['kind']!='image' for f in files):raise api.Rejected('IMAGE_INPUTS_ONLY')
    if not files and (edit_requested(text) or composite_requested(text)):raise api.Rejected('IMAGE_REQUIRED')
    if composite_requested(text) and len(files)<2:raise api.Rejected('IMAGE_COMPOSITE_INPUT')
    references=re.findall(r'(?:\u56fe|圖)\s*([一二三四五六七八九十]|[1-9][0-9]*)|\bimage\s*([1-9][0-9]*)\b',text,re.I)
    positions={v:i for i,v in enumerate('一二三四五六七八九十',1)}
    if files and any((int(x or y) if (x or y).isascii() else positions[x or y])>len(files) for x,y in references):raise api.Rejected('IMAGE_REFERENCE_REQUIRED')
    sources=[]
    if files:
        from attachment_protocol import clean_content
        try:
            parts=clean_content([{'type':'text','text':text}]+[{'type':'image_url','image_url':{'url':f['image'],'detail':'low'}} for f in files],images_allowed=True)
            sources=[p['image_url']['url'].split(',',1)[1] for p in parts[1:]]
        except (ValueError,KeyError,TypeError):raise api.Rejected('ATTACHMENT_INVALID') from None
    if not dispatch_policy.permits(api, 'images'):raise api.Rejected('IMAGE_UNAVAILABLE',503)
    settings=api.platform_settings(actor,identity)
    try:route=api.platform_request(settings,'/images/config')
    except Exception:raise api.Rejected('IMAGE_UNAVAILABLE',503) from None
    if route.get('model')!='gemini-3.1-flash-image' or not re.fullmatch('[a-f0-9]{64}',str(route.get('revision',''))):raise api.Rejected('IMAGE_UNAVAILABLE',503)
    settings.update(model=route['model'],revision=route['revision'])
    if sources:
        if route.get('editing') is not True or route.get('max_images',1)<len(sources):raise api.Rejected('IMAGE_UNAVAILABLE',503)
        settings['_images']=sources
    settings['_meter']=api.MeteredCall(api.model_access.journal(api.ROOT,actor,'general',route['model']) if api.stripe_billing.enabled() else api.usage_journal('platform'),'personal',actor,task=identity,purpose='image_composition' if len(sources)>1 else 'image_editing' if sources else 'image_generation',model=route['model'])
    return settings

def artifact(data,kind):
    if type(data)!=str or len(data)>5500000:raise ValueError('Image too large')
    raw=base64.b64decode(data,validate=True)
    if len(raw)>LIMIT:raise ValueError('Image too large')
    with Image.open(io.BytesIO(raw)) as im:
        if im.format not in ('PNG','JPEG') or getattr(im,'n_frames',1)!=1 or not 0<im.width*im.height<=4200000:raise ValueError('Invalid image')
        im.load()
        # Re-encode pixels only; metadata and executable content are never retained.
        out=io.BytesIO();im.convert('RGB').save(out,format='JPEG' if kind=='jpg' else 'PNG',**({'quality':92} if kind=='jpg' else {}))
    raw=out.getvalue()
    if len(raw)>LIMIT:raise ValueError('Image too large')
    return {'name':'GuDuu-image.'+kind,'format':kind,'encoding':'base64','content':base64.b64encode(raw).decode('ascii'),'size':len(raw),'digest':hashlib.sha256(raw).hexdigest()}

def generate(settings,text,kind,cancelled):
    from guduu_personal.privacy import privacy_boundary
    privacy_boundary.deny_media_egress()
    meter=settings['_meter'];meter.reserve([{'role':'user','content':text}],8192,image_input_bound=8192*len(settings.get('_images',[])))
    try:
        if cancelled():raise RuntimeError('STOPPED')
        payload={'prompt':text,'revision':settings['revision']}
        if settings.get('_images'):payload['images']=settings['_images']
        with httpx.Client(timeout=55,trust_env=False,follow_redirects=False) as client:
            meter.dispatch();deadline=time.monotonic()+55
            execution_replay.record('http_request',{'payload':payload})
            with client.stream('POST',settings['endpoint']+'/images/generate',headers={'Authorization':'Bearer '+settings['key']},json=payload) as response:
                content=bytearray()
                for chunk in response.iter_bytes():
                    content.extend(chunk)
                    if len(content)>5600000 or time.monotonic()>deadline:raise ValueError('Image response too large')
                import json
                execution_replay.record('http_response',{'status':response.status_code,'body_base64':base64.b64encode(content).decode('ascii')})
                value=json.loads(content)
                meter.finish(value.get('usage'))
                if response.status_code!=200:raise ValueError('Image service unavailable')
        if cancelled():raise RuntimeError('STOPPED')
        if value.get('model')!=settings['model']:raise ValueError('Model changed')
        if value.get('image') is None:
            return '未產生圖片：模型未返回可用圖片，可能需要調整描述。',value.get('usage',{}),None
        image=artifact(value['image'],kind)
        if len(settings.get('_images',[]))>1:
            image['name']='GuDuu-composite-image.'+kind
            return '圖片已合成並另存為新檔，可預覽或下載。',value.get('usage',{}),image
        if settings.get('_images'):image['name']='GuDuu-edited-image.'+kind
        return ('圖片已修改並另存為新檔，可預覽或下載。' if settings.get('_images') else '圖片已產生，可預覽或下載。'),value.get('usage',{}),image
    finally:meter.finish()
