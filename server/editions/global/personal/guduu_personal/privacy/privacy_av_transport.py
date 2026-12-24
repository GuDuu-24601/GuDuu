# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Exact approved AV references within the existing one-use complete-payload gate."""
import os
from pathlib import Path
from guduu_personal.billing import task_budget
from guduu_personal.privacy import privacy_av_review


AUDIO_MODEL_POLICY = Path('/platform/privacy-audio-models-v1')


def audio_models():
    # Explicit environment configuration takes precedence, including an empty list.
    value = os.environ.get('GUDUU_PRIVACY_AUDIO_MODELS')
    if value is None:
        try:
            if AUDIO_MODEL_POLICY.is_symlink():
                return set()
            with AUDIO_MODEL_POLICY.open('rb') as policy:
                data = policy.read(4097)
            if len(data) > 4096:
                return set()
            value = data.decode('ascii')
        except (OSError, UnicodeError):
            return set()
    return {model.strip() for model in value.split(',') if model.strip()}


def audio_model(model):
    return isinstance(model, str) and model in audio_models()


def compatible_route(endpoint, route):
    from guduu_personal.privacy import privacy_boundary
    actual = route['actual_model']
    if not audio_model(actual):
        return False
    wire_model = route['model']
    try:
        registered = privacy_boundary.platform_route(endpoint + '/chat/completions', wire_model)
    except RuntimeError:
        return False
    return registered[1] == actual if registered else audio_model(wire_model)


def current():
    context=task_budget._context.get()
    if context is None:raise RuntimeError('LOCAL_PRIVACY_MEDIA_UNAPPROVED')
    host,owner,task=context
    with host.database() as c:
        doc=privacy_av_review.approved(host,c,owner)
        turn=c.execute('SELECT thread,status FROM turns WHERE actor=? AND id=?',(owner,task)).fetchone()
        if not turn or turn['thread']!=doc['thread'] or turn['status']!='pending' or not host.account(c,owner).get('enabled'):raise RuntimeError('LOCAL_PRIVACY_MEDIA_UNAPPROVED')
        return doc


def reference(part):
    if part.get('type')=='privacy_av':raise RuntimeError('LOCAL_PRIVACY_MEDIA_UNAPPROVED')
    audio=part.get('type')=='input_audio'
    video=part.get('type')=='image_url' and type(part.get('image_url')) is dict and str(part['image_url'].get('url','')).startswith('data:video/')
    if not audio and not video:return None
    doc=current()
    expected=wire(doc)
    if part!=expected:raise RuntimeError('LOCAL_PRIVACY_MEDIA_UNAPPROVED')
    return {'type':'privacy_av','id':doc['id'],'sha256':doc['digest'],'format':doc['format'],'duration':doc['duration']}


def wire(doc):
    if doc['format']=='wav':return {'type':'input_audio','input_audio':{'data':doc['data'],'format':'wav'}}
    return {'type':'image_url','image_url':{'url':'data:video/mp4;base64,'+doc['data'],'detail':'low'}}


def validate(ref,doc):
    if ref!={'type':'privacy_av','id':doc['id'],'sha256':doc['digest'],'format':doc['format'],'duration':doc['duration']}:raise RuntimeError('LOCAL_PRIVACY_MEDIA_CHANGED')


def parts(payload):
    return [p for m in payload.get('messages',[]) if type(m) is dict and type(m.get('content')) is list for p in m['content'] if type(p) is dict and p.get('type')=='privacy_av']


def previews(payload):
    refs=parts(payload)
    if not refs:return []
    doc=current()
    for ref in refs:validate(ref,doc)
    return [{'id':doc['id'],'sha256':doc['digest'],'data':doc['data'],'mime':doc['mime'],'duration':doc['duration']}]


def materialize(payload,expected):
    if parts(payload)!=parts(expected):raise RuntimeError('LOCAL_PRIVACY_MEDIA_CHANGED')
    if not parts(payload):return payload
    doc=current()
    if doc['format']=='wav' and not audio_model(payload.get('model')):raise RuntimeError('LOCAL_PRIVACY_AUDIO_MODEL_UNSUPPORTED')
    for message in payload['messages']:
        if type(message['content']) is not list:continue
        for i,part in enumerate(message['content']):
            if part.get('type')=='privacy_av':validate(part,doc);message['content'][i]=wire(doc)
    return payload
