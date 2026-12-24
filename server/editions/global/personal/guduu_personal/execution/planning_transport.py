# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Use the existing metered vision adapter for planning from uploaded media."""
import asyncio
import json
from guduu_personal.privacy import privacy_http as httpx
from guduu_personal.billing import task_budget
from guduu_personal.billing import usage_transport


def post(client, settings, *, messages, max_tokens, files=()):
    media=[f for f in files if f.get('kind') in ('image','video')]
    if not media:
        return usage_transport.post(client,settings,messages=messages,max_tokens=max_tokens)
    # Persist only the response/checkpoint hash; original media stays in its existing
    # encrypted attachment record. SingleCall retains routing, admission and no-retry.
    async def dispatch(cfg, rows, media_identity=None):
        from guduu_personal.models.runtime import SingleCall, LLMSettings, Message
        limit=min(max_tokens,cfg.get('_free_output_limit') or max_tokens)
        llm=SingleCall(LLMSettings(provider='openai',base_url=cfg['endpoint'],api_key=cfg['key'],model=cfg['model'],
            max_tokens=limit,timeout=100,max_retries=0,stream=False,vision='off'),meter=cfg.get('_meter'),
            final_route=cfg.get('_final_route'),pictures=[f['image'] if f['kind']=='image' else f['video'] for f in media],
            picture_detail='high' if any(f.get('pdf_page') for f in media) else 'low')
        try:
            result=await llm.ask([Message(**row) for row in rows])
            return {'choices':[{'finish_reason':result.finish_reason,'message':{'content':result.content}}],'usage':result.usage}
        finally:await llm.close()
    identity=task_budget.key('planning-media',[[f.get('id'),f.get('digest'),f.get('image'),f.get('video')] for f in media])
    result=asyncio.run(task_budget.cached_generate(dispatch,settings,messages,media_identity=identity))
    return httpx.Response(200,json=result,request=httpx.Request('POST','https://planning.invalid'))
