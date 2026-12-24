# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Bounded native Gemini wire contract shared by account and gateway services."""
import json
import re

MAX_BODY = 196608
MAX_OUTPUT = 8192
MODELS = frozenset(('gemini-3.8-flash', 'gemini-3.1-flash-lite'))


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()


def clean_request(body):
    if type(body) is not dict or set(body) - {'contents', 'systemInstruction', 'tools', 'toolConfig', 'generationConfig', 'safetySettings'}:
        raise ValueError('UNSUPPORTED_GEMINI_REQUEST')
    if len(canonical(body)) > MAX_BODY:
        raise ValueError('REQUEST_TOO_LARGE')
    if not isinstance(body.get('contents'), list) or not 1 <= len(body['contents']) <= 512:
        raise ValueError('INVALID_CONTENTS')
    # This first integration supports text/code and local function calls. Native
    # paid search, remote files and caches require their own metering contracts.
    rows = body['contents'] + ([body['systemInstruction']] if 'systemInstruction' in body else [])
    for row in rows:
        if type(row) is not dict or set(row) - {'role', 'parts'} or row.get('role', 'system') not in ('user', 'model', 'system'):
            raise ValueError('INVALID_CONTENTS')
        if type(row.get('parts')) is not list or not row['parts']:
            raise ValueError('INVALID_PARTS')
        for part in row['parts']:
            if type(part) is not dict or set(part) - {'text', 'functionCall', 'functionResponse', 'thoughtSignature', 'thought'}:
                raise ValueError('UNSUPPORTED_PART')
            if 'text' in part and type(part['text']) is not str:
                raise ValueError('INVALID_TEXT')
    if type(body.get('tools', [])) is not list:
        raise ValueError('INVALID_TOOLS')
    for tool in body.get('tools', []):
        if type(tool) is not dict or set(tool) != {'functionDeclarations'} or type(tool['functionDeclarations']) is not list:
            raise ValueError('REMOTE_TOOLS_DISABLED')
        for declaration in tool['functionDeclarations']:
            if type(declaration) is not dict or not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_.-]{0,63}', declaration.get('name', '')):
                raise ValueError('INVALID_FUNCTION')
    config = body.get('generationConfig', {})
    if type(config) is not dict or config.get('candidateCount', 1) != 1:
        raise ValueError('INVALID_GENERATION_CONFIG')
    maximum = config.get('maxOutputTokens', MAX_OUTPUT)
    if type(maximum) is not int or maximum < 1:
        raise ValueError('INVALID_OUTPUT_LIMIT')
    return {**body, 'generationConfig': {**config, 'candidateCount': 1, 'maxOutputTokens': min(maximum, MAX_OUTPUT)}}


def native_usage(raw):
    value = raw.get('usageMetadata', {})
    if type(value) is not dict:
        raise ValueError('MODEL_USAGE_UNKNOWN')
    prompt = value.get('promptTokenCount')
    visible = value.get('candidatesTokenCount', 0)
    thoughts = value.get('thoughtsTokenCount', 0)
    total = value.get('totalTokenCount')
    cached = value.get('cachedContentTokenCount', 0)
    if any(type(v) is not int or not 0 <= v <= 10**9 for v in (prompt, visible, thoughts, total, cached)) or total != prompt + visible + thoughts or cached > prompt:
        raise ValueError('MODEL_USAGE_UNKNOWN')
    usage = {'prompt_tokens': prompt, 'completion_tokens': visible + thoughts, 'total_tokens': total,
             'prompt_tokens_details': {'cached_tokens': cached},
             'completion_tokens_details': {'reasoning_tokens': thoughts}}
    return usage

