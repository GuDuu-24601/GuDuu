# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Bind approved image bytes to full-payload references; never send pixels to gateway."""
from guduu_personal.context import private_chat_context
import copy
from guduu_personal.billing import task_budget
from guduu_personal.privacy import privacy_media_review
from guduu_personal.privacy import privacy_av_transport


def current():
    context=task_budget._context.get()
    if context is None:raise RuntimeError('LOCAL_PRIVACY_MEDIA_UNAPPROVED')
    host,owner,task=context
    with host.database() as c:
        doc=privacy_media_review.approved(host,c,owner)
        turn=c.execute('SELECT thread,status FROM turns WHERE actor=? AND id=?',(owner,task)).fetchone()
        if not turn or turn['thread']!=doc['thread'] or turn['status']!='pending' or not host.account(c,owner).get('enabled'):raise RuntimeError('LOCAL_PRIVACY_MEDIA_UNAPPROVED')
        return doc


def references(payload):
    result=copy.deepcopy(payload)
    for message in result.get('messages',[]):
        if type(message) is not dict or type(message.get('content')) is not list:continue
        for i,part in enumerate(message['content']):
            if type(part) is not dict:continue
            selected=private_chat_context.translate(part)
            if selected is not None:
                message['content'][i]=selected
                continue
            av=privacy_av_transport.reference(part)
            if av is not None:
                message['content'][i]=av;continue
            if part.get('type')=='privacy_image':raise RuntimeError('LOCAL_PRIVACY_MEDIA_UNAPPROVED')
            if part.get('type')!='image_url':continue
            doc=current()
            if set(part)!={'type','image_url'} or type(part['image_url']) is not dict or set(part['image_url'])-{'url','detail'}:raise RuntimeError('LOCAL_PRIVACY_MEDIA_UNAPPROVED')
            if part['image_url'].get('url')!='data:image/png;base64,'+doc['image'] or part['image_url'].get('detail','low') not in ('low','high'):raise RuntimeError('LOCAL_PRIVACY_MEDIA_UNAPPROVED')
            message['content'][i]={'type':'privacy_image','id':doc['id'],'sha256':doc['digest'],'width':doc['width'],'height':doc['height'],'detail':part['image_url'].get('detail','low')}
    return result


def parts(payload):
    return [p for m in payload.get('messages',[]) if type(m) is dict and type(m.get('content')) is list for p in m['content'] if type(p) is dict and p.get('type')=='privacy_image']


def previews(payload):
    found=parts(payload)
    av=privacy_av_transport.previews(payload)
    if not found:return av
    doc=current()
    if any(p['id']!=doc['id'] or p['sha256']!=doc['digest'] for p in found):raise RuntimeError('LOCAL_PRIVACY_MEDIA_UNAPPROVED')
    return [{'id':doc['id'],'sha256':doc['digest'],'image':doc['image']}]+av


def materialize(payload,expected):
    if parts(payload)!=parts(expected):raise RuntimeError('LOCAL_PRIVACY_MEDIA_CHANGED')
    result=copy.deepcopy(payload)
    if private_chat_context._media.get():
        def layout(packet):
            return [(index, position, part) for index, message in enumerate(packet['messages'])
                    if isinstance(message['content'],list) for position,part in enumerate(message['content'])
                    if part.get('type') in ('privacy_av','privacy_image')]
        if any(part.get('type') not in ('text','privacy_av','privacy_image')
               for message in payload['messages'] if isinstance(message['content'],list)
               for part in message['content']) or layout(payload) != layout(expected):
            raise RuntimeError('LOCAL_PRIVACY_MEDIA_CHANGED')
        if any(ref.get('format')=='wav' for _,_,ref in layout(payload)) and not privacy_av_transport.audio_model(payload.get('model')):
            raise RuntimeError('LOCAL_PRIVACY_AUDIO_MODEL_UNSUPPORTED')
        for m in result['messages']:
            if isinstance(m.get('content'),list):
                for i,p in enumerate(m['content']):
                    if p.get('type') in ('privacy_image','privacy_av'):
                        wire=private_chat_context.translate(p,restore=True)
                        if wire is None:raise RuntimeError('LOCAL_PRIVACY_MEDIA_CHANGED')
                        m['content'][i]=wire
        return result
    result=privacy_av_transport.materialize(result,expected)
    if not parts(result):return result
    doc=current()
    for m in result['messages']:
        if type(m['content']) is not list:continue
        for i,p in enumerate(m['content']):
            if p.get('type')!='privacy_image':continue
            if p['id']!=doc['id'] or p['sha256']!=doc['digest'] or p['width']!=doc['width'] or p['height']!=doc['height']:raise RuntimeError('LOCAL_PRIVACY_MEDIA_CHANGED')
            m['content'][i]={'type':'image_url','image_url':{'url':'data:image/png;base64,'+doc['image'],'detail':p['detail']}}
    return result


def billable_messages(payload):
    # Preserve the existing conservative per-image admission estimate after pixels
    # are replaced by tiny references for the local gateway.
    return payload['messages']+[{'role':'user','content':' '*12000} for _ in parts(payload)]+[{'role':'user','content':' '*80000} for _ in privacy_av_transport.parts(payload)]
