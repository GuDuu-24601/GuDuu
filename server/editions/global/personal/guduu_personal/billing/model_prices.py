# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Versioned, global standard Vertex text tariffs, verified 2026-11-06.

Costs are integer nanodollars. Fail closed for unknown model, location, tier,
expired price, or unsupported receipt. No estimates are called actual usage.
"""
from datetime import datetime, timezone
from decimal import Decimal
from model_policy import pool

VERSION = 'vertex-global-standard-20261114-v2-gemini-cli-20261206'
SOURCES = ['https://cloud.google.com/model-garden/pricing', 'https://cloud.google.com/model-garden/partner-models/pricing']

def stamp(value):
    return int(datetime.fromisoformat(value).replace(tzinfo=timezone.utc).timestamp())

START = stamp('2026-11-06')
CHANGE = stamp('2027-01-01')
END = stamp('2027-02-01')  # Operator must review prices before extending validity.


def tariff(model, now, location='global', tier='standard'):
    if location != 'global' or tier != 'standard' or not START <= now < END:
        raise ValueError('MODEL_PRICE_UNAVAILABLE')
    model = model.removeprefix('google/')
    rows = {'claude-fable-5': ('10','50','1','12.5','20'),
            'claude-fable-5-1': ('10','50','.25','12.5','20'),
            'claude-opus-5-5': ('4','20','.2','5','8'),
            'claude-sonnet-5-5': ('2','10','.1','2.5','4')}
    rows['gemini-2.5-flash-lite']=('.10','.40','.01','0','0')
    # Global standard text tariff verified 2026-11-14; retain retired tariffs for receipts.
    rows['gemini-3.1-flash-lite']=('.25','1.50','.025','0','0')
    rows['gemini-3.1-flash-image']=('.5','3','.05','0','0')
    # Preserve the previously integrated standard rates.
    # No promotional credits, price-validity extension or funding changes.
    if now >= stamp('2026-11-17'):
        rows['gemini-4-carbon']=('4','20','.2','0','0')
        rows['gemini-4-argon']=('4','20','.2','0','0')
        rows['gemini-4-hydrogen']=('1.5','7.5','.075','0','0')
    # Verified 2026-12-12 on Google's price page: $3 / $15, cache read $0.15, global standard.
    if now >= stamp('2026-11-18'):
        rows['gemini-4-neon']=('3','15','.15','0','0')
    if model == 'gemini-3.8-flash':
        row = ('.75','3.75','.075','0','0') if now < CHANGE else ('1.5','7.5','.15','0','0')
    else:
        row = rows.get(model)
    if row is None:
        raise ValueError('MODEL_PRICE_UNAVAILABLE')
    return {'version': VERSION, 'model': model, 'pool': pool(model), 'location': location, 'tier': tier,
            'image':60000 if model=='gemini-3.1-flash-image' else 0,
            'expires': min(END, CHANGE) if model == 'gemini-3.8-flash' and now < CHANGE else END,
            **dict(zip(('input','output','cached','write5','write60'), [int(Decimal(x)*1000) for x in row]))}


def receipt(value):
    if type(value) is not dict:
        raise ValueError('MODEL_USAGE_UNKNOWN')
    prompt, output, total = (value.get(k) for k in ('prompt_tokens','completion_tokens','total_tokens'))
    details = value.get('prompt_tokens_details') or {}
    if type(details) is not dict:
        raise ValueError('MODEL_USAGE_UNKNOWN')
    cached, w5, w60 = (details.get(k, 0) for k in ('cached_tokens','cache_write_5m_tokens','cache_write_1h_tokens'))
    nums = (prompt, output, total, cached, w5, w60)
    if any(type(v) is not int or not 0 <= v <= 10**9 for v in nums) or total != prompt+output or cached+w5+w60 > prompt:
        raise ValueError('MODEL_USAGE_UNKNOWN')
    output_details=value.get('completion_tokens_details') or {}
    if type(output_details) is not dict:raise ValueError('MODEL_USAGE_UNKNOWN')
    image=output_details.get('image_tokens')
    if image is not None and (type(image) is not int or not 0<=image<=output):raise ValueError('MODEL_USAGE_UNKNOWN')
    return {'image':image, 'input':prompt-cached-w5-w60, 'output':output-(image or 0), 'cached':cached, 'write5':w5, 'write60':w60}


def cost(rate, counts):
    if any(counts.get(k,0) and not rate[k] for k in ('write5','write60')):
        raise ValueError('MODEL_USAGE_UNKNOWN')
    if rate.get('image') and counts.get('image') is None or counts.get('image') and not rate.get('image'):raise ValueError('MODEL_USAGE_UNKNOWN')
    return sum(counts.get(k, 0)*rate[k] for k in ('input','output','cached','write5','write60'))+(counts.get('image') or 0)*rate.get('image',0)
