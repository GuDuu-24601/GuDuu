# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Single-attempt metered L2 media transport using the personal dialogue bounds."""
import json
import attachment_protocol


def post_media(client,settings,*,messages,media,max_tokens):
    if not 1<=len(media)<=3 or sum(v[0]=='video' for v in media)>1: raise ValueError('MEDIA_LIMIT')
    model=settings.get('_selection',{}).get('actual_model',settings['model'])
    if not attachment_protocol.vision_model(model): raise ValueError('ATTACHMENT_MODEL')
    if any(v[0]=='video' for v in media) and not attachment_protocol.video_model(model): raise ValueError('ATTACHMENT_MODEL')
    meter=settings.get('_meter')
    if meter is None: raise ValueError('METER_REQUIRED')
    text=json.loads(messages[-1]['content'])
    text['media_order']=[identity for _,identity,_ in media]
    content=[{'type':'text','text':json.dumps(text,ensure_ascii=False)}]
    for kind,identity,url in media:
        if kind not in ('image','video') or not url.startswith('data:'+kind+'/'): raise ValueError('INVALID_MEDIA')
        content.append({'type':'image_url','image_url':{'url':url,'detail':'low'}})
    content=attachment_protocol.clean_content(content,images_allowed=True)
    wire=messages[:-1]+[dict(messages[-1],content=content)]
    # Same conservative bounds as runtime.SingleCall: never count base64 as text
    # or omit media from the hold. Provider receipt remains actual usage.
    reservation=messages[:-1]+[dict(messages[-1],content=content[0]['text'])]+[{'role':'user','content':' '*sum(80000 if kind=='video' else 12000 for kind,_,_ in media)}]
    limit=min(max_tokens,settings.get('_free_output_limit') or max_tokens)
    bounded=meter.reserve(reservation,limit)
    try:
        key=meter.dispatch_key()
        meter.dispatch()
        response=client.post(settings['endpoint'].rstrip('/')+'/chat/completions',
            headers={'Authorization':'Bearer '+(key if key is not None else settings['key'])},
            json={'model':settings['model'],'stream':False,'messages':wire,'max_tokens':bounded if type(bounded) is int else limit})
        usage=None
        if len(response.content)<=100000:
            try:
                body=response.json()
                if type(body) is dict: usage=body.get('usage')
            except (ValueError,TypeError): pass
        meter.finish(usage)
        return response
    finally:
        meter.finish()
