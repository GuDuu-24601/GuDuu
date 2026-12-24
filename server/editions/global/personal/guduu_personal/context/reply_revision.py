# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Explicit human-confirmed edit of the registered AI's answer to that human."""
import hashlib
import json
import re
from urllib.parse import quote
from guduu_personal.privacy import privacy_http as httpx
from guduu_personal.channel import channel_identity


def publish(app, actor, body):
    if (set(body) != {'action', 'revision', 'room', 'event', 'text', 'expected'}
            or type(body['revision']) is not str or not re.fullmatch('[a-f0-9]{32}', body['revision'])
            or type(body['room']) is not str or not body['room'].startswith('!') or len(body['room']) > 255
            or type(body['event']) is not str or not body['event'].startswith('$') or len(body['event']) > 255
            or type(body['expected']) is not str or len(body['expected']) > 255
            or type(body['text']) is not str or not body['text'].strip() or len(body['text']) > 16000):
        raise app.Rejected('INVALID_REQUEST')
    room, event = body['room'], body['event']
    base = app.MATRIX + '/_matrix/client/v3/rooms/' + quote(room, safe='')
    with httpx.Client(timeout=15, trust_env=False, follow_redirects=False,
                      headers={'Authorization': app.request.headers.get('Authorization', '')}) as human:
        who = human.get(app.MATRIX + '/_matrix/client/v3/account/whoami'); who.raise_for_status()
        caller = who.json().get('user_id', '')
        if channel_identity.actor_for(app, caller) != actor:
            raise app.Rejected('FORBIDDEN', 403)
        channel_identity.guard(app, human, room, caller)
        original = human.get(base + '/event/' + quote(event, safe='')); original.raise_for_status(); original = original.json()
        content = original.get('content', {})
        source_id = content.get('m.relates_to', {}).get('m.in_reply_to', {}).get('event_id')
        if original.get('type') != 'm.room.message' or original.get('unsigned', {}).get('redacted_because') or not source_id:
            raise app.Rejected('REPLY_SOURCE_UNAVAILABLE', 409)
        source = human.get(base + '/event/' + quote(source_id, safe='')); source.raise_for_status(); source = source.json()
        if source.get('sender') != caller or source.get('unsigned', {}).get('redacted_because'):
            raise app.Rejected('FORBIDDEN', 403)
        matches = [r for r in channel_identity.registry() if r.get('user_id') == original.get('sender')]
        if len(matches) != 1:
            raise app.Rejected('FORBIDDEN', 403)
        owner = matches[0]['owner']
        # Only the AI's own owner may publish revisions of its replies; never use
        # another account's AI credential on the caller's behalf.
        if owner != caller:
            raise app.Rejected('FORBIDDEN', 403)
        credential = channel_identity.credential(app, channel_identity.actor_for(app, owner), owner)
        channel_identity.guard(app, human, room, owner, credential['user_id'])
        fingerprint = hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest()
        # Bind the transaction to its exact content. Recovery can only repeat the
        # same Matrix transaction; it cannot replay a stale revision with a new ID.
        with app.database() as c:
            c.execute('CREATE TABLE IF NOT EXISTS personal_reply_publications (actor TEXT NOT NULL, id TEXT NOT NULL, fingerprint TEXT NOT NULL, receipt TEXT, PRIMARY KEY(actor,id))')
            old = c.execute('SELECT * FROM personal_reply_publications WHERE actor=? AND id=?', (actor, body['revision'])).fetchone()
            if old and old['fingerprint'] != fingerprint:
                raise app.Rejected('TASK_CHANGED', 409)
            if old and old['receipt']:
                return {'event_id': old['receipt']}
            if not old:
                related = human.get(base + '/relations/' + quote(event, safe='') + '/m.replace/m.room.message', params={'limit': 100}); related.raise_for_status(); related = related.json()
                if related.get('next_batch'):
                    raise app.Rejected('TASK_CHANGED', 409)
                edits = [e for e in related.get('chunk', []) if e.get('sender') == original['sender'] and not e.get('unsigned', {}).get('redacted_because')]
                latest = max(edits, key=lambda e: (e.get('origin_server_ts', 0), e.get('event_id', '')), default={})
                if latest.get('event_id', '') != body['expected']:
                    raise app.Rejected('TASK_CHANGED', 409)
                c.execute('INSERT INTO personal_reply_publications VALUES (?,?,?,NULL)', (actor, body['revision'], fingerprint))
        with httpx.Client(timeout=15, trust_env=False, follow_redirects=False,
                          headers={'Authorization': 'Bearer ' + credential['access_token']}) as bot:
            who = bot.get(app.MATRIX + '/_matrix/client/v3/account/whoami'); who.raise_for_status()
            if who.json().get('user_id') != original['sender']:
                raise app.Rejected('FORBIDDEN', 403)
            channel_identity.guard(app, human, room, caller, original['sender'])
            fresh = human.get(base + '/event/' + quote(event, safe='')); fresh.raise_for_status()
            if fresh.json().get('unsigned', {}).get('redacted_because'):
                raise app.Rejected('REPLY_SOURCE_UNAVAILABLE', 409)
            updated = {k: v for k, v in content.items() if k in ('msgtype', 'm.relates_to', 'co.guduu.ai_process')}
            updated.update(body=body['text'], msgtype='m.text', **{'m.mentions': {'user_ids': []}, 'co.guduu.reply_revision': body['revision']})
            result = bot.put(base + '/send/m.room.message/reply-revision-' + actor[:24] + '-' + body['revision'], json={
                'msgtype': 'm.text', 'body': '* ' + body['text'], 'm.new_content': updated,
                'm.mentions': {'user_ids': []}, 'm.relates_to': {'rel_type': 'm.replace', 'event_id': event}})
            result.raise_for_status(); receipt = result.json().get('event_id')
            if type(receipt) is not str or not receipt.startswith('$'):
                raise app.Rejected('REPLY_PUBLISH_UNKNOWN', 503)
        with app.database() as c:
            from guduu_personal.channel.channel_dialogue import request_id
            bot_actor = channel_identity.actor_for(app, owner)
            saved = c.execute('SELECT document FROM personal_channel_replies WHERE actor=? AND room=? AND event=?', (bot_actor, room, source_id)).fetchone()
            if saved:
                document = app.unseal(bot_actor, request_id(room, source_id), saved['document'])
                if document.get('reply_event') == event:
                    document.setdefault('original_reply', document.get('reply'))
                    document['reply'] = body['text']
                    document['reply_revision_event'] = receipt
                    c.execute('UPDATE personal_channel_replies SET document=? WHERE actor=? AND room=? AND event=?',
                        (app.seal(bot_actor, request_id(room, source_id), document), bot_actor, room, source_id))
            c.execute('UPDATE personal_reply_publications SET receipt=? WHERE actor=? AND id=?', (receipt, actor, body['revision']))
        return {'event_id': receipt}
