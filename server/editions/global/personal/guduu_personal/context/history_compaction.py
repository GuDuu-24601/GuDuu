# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Fit eligible same-chat exchanges into the existing history budget."""
import json
import re

from guduu_personal.files.attachment_history import messages

# Extract whole sentences verbatim, keeping speakers and chronology intact.
FACT = re.compile(r"\d|\b(?:decided|agreed|instead|committed|promise[d]?|will|deadline|cancelled|canceled)\b|\u51b3定|決定|改\u4e3a|改為|取消|承\u8bfa|承諾|截止|\u8d1f\u8d23|負責", re.I)
BREAK = re.compile(r"(?<=[。！？])|(?<=[.!?])\s+|\n+")


def size(rows):
    return len(json.dumps(rows, ensure_ascii=False).encode())


CARD = re.compile(r"```guduu-action\s*\n")
OMITTED_APP_REPLY = "[Earlier reply omitted: it proposed no app card]"


def without_failed_app_replies(turns):
    """For an app request, drop earlier replies to app requests that offered no card.

    Those replies (for example a claim that the app cannot be operated) are imitated by the
    model and override the current skill. The owner's own words stay; card and receipt
    turns stay unchanged.
    """
    from guduu_personal.catalog import app_skill
    if not app_skill.selected():
        return turns
    kept = []
    for turn in turns:
        reply = turn.get('reply')
        if (isinstance(reply, str) and not CARD.search(reply) and not turn.get('native_action_receipt')
                and app_skill.partitions(turn.get('text'))):
            turn = {**turn, 'reply': OMITTED_APP_REPLY}
        kept.append(turn)
    return kept


def compact_history(turns, *, byte_limit=40000, single_turn_limit=100000):
    if not turns:
        return []
    turns = without_failed_app_replies(turns)
    pairs = [messages(turn) for turn in turns]
    start = max(0, len(pairs) - 10)
    recent = [row for pair in pairs[start:] for row in pair]
    while len(recent) > 2 and size(recent) > byte_limit:
        del recent[:2]
        start += 1
    if size(recent) > single_turn_limit:
        recent = []
        start = len(pairs)
    if not start:
        return recent

    excerpts = []
    # Never reintroduce media metadata, generated artifacts or action payloads.
    # Prefer newer facts; reserve at least seven full recent exchanges when available.
    for turn, pair in reversed(list(zip(turns[:start], pairs[:start]))):
        if any(turn.get(k) for k in ('attachments', 'generated_file', 'file_bundle', 'native_action_receipt', 'connection_task', 'email_draft')):
            continue
        clipped = []
        for row in pair:
            sentences = [s for s in BREAK.split(row['content']) if 0 < len(s) <= 480 and FACT.search(s)]
            clipped.append({'role': row['role'], 'content': '\n'.join(sentences[-4:])})
        if not any(row['content'] for row in clipped):
            continue
        for row in clipped:
            if not row['content']:
                row['content'] = '[Earlier text omitted]'
        trial = clipped + excerpts
        available = 20 - len(trial)
        # Do not evict a newer decision or correction to make room for an older one.
        displaced = recent[:-available]
        if any(FACT.search(row['content']) for row in displaced):
            break
        if size(trial + recent[-available:]) <= byte_limit:
            excerpts = trial
        if len(excerpts) == 6:
            break
    return excerpts + recent[-(20 - len(excerpts)):]
