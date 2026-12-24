# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Operator-chosen generation limits for Claude on Vertex, by task difficulty.

Nothing here runs unless the gateway configuration contains `claude_generation`.
The tier is chosen by the gateway from its own signed route, never by a caller,
and it only widens the output bound, the wall-clock deadline and the thinking
effort of one request. It grants no model, pool, budget or tool access.
"""
import base64
import json
import re

DIFFICULTIES = ('standard', 'complex', 'expert')
EFFORTS = ('low', 'medium', 'high', 'xhigh', 'max')
OUTPUT_FLOOR, OUTPUT_CEILING = 8192, 64000
DEADLINES = tuple(range(120, 301, 30))
TEXT_LIMIT = 16000
# A private tier may widen the visible reply up to what one history message may carry.
TEXT_CEILING = 32000
# A caller names a profile; the gateway maps it to its own tier table. Channel replies are
# visible to every member and block a shared worker, so they get a separate, optional table.
PROFILES = {'private_dialogue': 'tiers', 'channel_dialogue': 'channel_tiers'}
NOTICE = '\n\n[The reply reached its output limit and is incomplete.]'
_MODEL = re.compile(r'claude-(opus|sonnet|haiku|fable|mythos)-([0-9]+)(?:-([0-9]{1,2}))?(?:@[0-9]{8})?')


def validate(config):
    """Return the normalized setting or raise ValueError; unknown keys are refused."""
    if type(config) is not dict or set(config) - {'tiers', 'channel_tiers', 'truncated_replies', 'google_models'}:
        raise ValueError('Invalid Claude generation setting')
    truncated = config.get('truncated_replies', False)
    if type(truncated) is not bool:
        raise ValueError('Invalid truncation setting')
    google = config.get('google_models', False)
    if type(google) is not bool:
        raise ValueError('Invalid Google model setting')
    return {'tiers': _tiers(config.get('tiers', {}), private=True), 'channel_tiers': _tiers(config.get('channel_tiers', {})),
            'truncated_replies': truncated, 'google_models': google}


def _tiers(tiers, private=False):
    if type(tiers) is not dict or set(tiers) - set(DIFFICULTIES):
        raise ValueError('Invalid Claude generation tiers')
    result = {}
    for name, tier in tiers.items():
        if type(tier) is not dict or set(tier) - ({'effort', 'max_tokens', 'timeout_seconds'} | ({'reply_characters'} if private else set())):
            raise ValueError('Invalid Claude generation tier')
        if 'effort' in tier and tier['effort'] not in EFFORTS:
            raise ValueError('Invalid effort')
        if 'max_tokens' in tier and (type(tier['max_tokens']) is not int or
                                     not OUTPUT_FLOOR < tier['max_tokens'] <= OUTPUT_CEILING):
            raise ValueError('Invalid output bound')
        if 'timeout_seconds' in tier and (type(tier['timeout_seconds']) is not int or
                                          tier['timeout_seconds'] not in DEADLINES):
            raise ValueError('Invalid deadline')
        # A larger answer needs time to arrive; refuse a bound without a deadline.
        if 'max_tokens' in tier and 'timeout_seconds' not in tier:
            raise ValueError('Output bound requires a deadline')
        # A longer reply needs the larger output bound; a channel message keeps the ordinary length.
        if 'reply_characters' in tier and (type(tier['reply_characters']) is not int
                or not TEXT_LIMIT < tier['reply_characters'] <= TEXT_CEILING or 'max_tokens' not in tier):
            raise ValueError('Invalid reply length')
        result[name] = dict(tier)
    return result


def efforts(model):
    """Effort levels this model accepts together with adaptive thinking, or ()."""
    match = _MODEL.fullmatch(model) if type(model) is str else None
    if not match:
        return ()
    family, version = match.group(1), (int(match.group(2)), int(match.group(3) or 0))
    if family in ('fable', 'mythos'):
        return EFFORTS
    if family == 'haiku':
        return EFFORTS if version >= (5, 5) else ()
    if version >= (4, 7):
        return EFFORTS
    if version >= (4, 6):
        return ('low', 'medium', 'high', 'max')
    return ()


def difficulty_of(route):
    """Read the difficulty from a route the gateway has already authenticated."""
    try:
        prefix, encoded, _ = route.split('.')
        if prefix != 'guduu-route':
            return None
        value = json.loads(base64.urlsafe_b64decode(encoded + '=' * (-len(encoded) % 4)))
        difficulty = value.get('difficulty')
        return difficulty if difficulty in DIFFICULTIES else None
    except Exception:
        return None


def profile_of(route):
    """The profile bound into an authenticated route; routes signed before profiles are private."""
    try:
        value = json.loads(base64.urlsafe_b64decode(route.split('.')[1] + '=' * (-len(route.split('.')[1]) % 4)))
        profile = value.get('profile', 'private_dialogue')
        return profile if profile in PROFILES else None
    except Exception:
        return None


def tier(config, model, difficulty, profile='private_dialogue'):
    """The limits for one request; empty when the setting does not apply."""
    if difficulty not in DIFFICULTIES or profile not in PROFILES or type(model) is not str:
        return {}
    setting = validate(config)
    gemini = model.startswith('google/gemini-')
    if not (model.startswith('claude-') or gemini and setting['google_models']):
        return {}
    chosen = dict(setting[PROFILES[profile]].get(difficulty, {}))
    # Gemini's compatible endpoint accepts low, medium and high reasoning effort.
    allowed = ('low', 'medium', 'high') if gemini else efforts(model)
    effort = chosen.pop('effort', None)
    if effort is not None and allowed:
        # Older models lack the top levels; step down instead of failing the request.
        while effort not in allowed:
            effort = EFFORTS[EFFORTS.index(effort) - 1]
        chosen['effort'] = effort
    return chosen


def apply(wire, chosen):
    """Add the tier's effort to a request body: adaptive thinking for Claude, keeping any
    format, or reasoning effort for a Gemini chat-completions body."""
    if chosen.get('effort') and str(wire.get('model', '')).startswith('google/'):
        wire['reasoning_effort'] = chosen['effort']
    elif chosen.get('effort'):
        wire['thinking'] = {'type': 'adaptive'}
        wire['output_config'] = {**wire.get('output_config', {}), 'effort': chosen['effort']}
    return wire


def truncated(config, chosen, *, finish_reason, maximum, decision_format):
    """Whether an incomplete reply may be delivered with a notice instead of discarded."""
    return (bool(chosen) and finish_reason == 'length' and decision_format is None
            and type(maximum) is int and maximum >= OUTPUT_FLOOR
            and validate(config)['truncated_replies'])


def text_limit(chosen):
    return chosen.get('reply_characters', TEXT_LIMIT)


# The same wording reads correctly in Simplified and Traditional Chinese.
NOTICE_ZH = '\n\n［已到上限，回答未完成。］'


def notice(text):
    """Chinese for a reply written in Chinese; Japanese (kana present) and others get English."""
    # CJK unified ideographs, and hiragana or katakana, by code point.
    han = sum(0x4e00 <= ord(c) <= 0x9fff for c in text[:2000])
    kana = any(0x3040 <= ord(c) <= 0x30ff for c in text[:2000])
    return NOTICE_ZH if han >= 20 and not kana else NOTICE


def clip(text, limit=TEXT_LIMIT):
    ending = notice(text)
    return text[:limit - len(ending)].rstrip() + ending
