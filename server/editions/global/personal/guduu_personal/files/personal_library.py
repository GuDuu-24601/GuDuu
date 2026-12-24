# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Read-only, actor-scoped search of retained conversations, generated files and sent upload names.

Queries are never saved or sent to a model. Each page scans at most 100 encrypted
turns; a cursor exposes remaining history instead of claiming an exhaustive result.
"""
import math
import re


def read(app, actor, body):
    if set(body) not in ({'action', 'revision', 'mode', 'query', 'cursor'}, {'action', 'revision', 'mode', 'query', 'cursor', 'collection'}):
        raise app.Rejected('INVALID_REQUEST')
    mode, query, cursor = body['mode'], body['query'], body['cursor']
    if mode not in ('search', 'files') or type(query) != str or len(query) > 120:
        raise app.Rejected('INVALID_REQUEST')
    query = query.strip().casefold()
    if mode == 'search' and not query:
        raise app.Rejected('INVALID_REQUEST')
    if cursor is not None and (type(cursor) != list or len(cursor) != 2 or
            type(cursor[0]) not in (int, float) or not math.isfinite(cursor[0]) or not 0 <= cursor[0] < 1e12 or
            type(cursor[1]) != str or not re.fullmatch(r'[a-f0-9]{32}', cursor[1])):
        raise app.Rejected('INVALID_REQUEST')
    collection = body.get('collection', '')
    if type(collection) is not str or (collection not in ('', 'saved') and not re.fullmatch(r'[a-f0-9]{32}', collection)):
        raise app.Rejected('INVALID_REQUEST')
    items, next_cursor = [], None
    restricted = getattr(app, 'resident_chat_actor', None) == actor
    with (app.database(readonly=True) if restricted else app.database()) as c:
        args = [actor]
        where = ''
        if collection:
            from guduu_personal.files import library_collections
            saved = c.execute('SELECT document FROM library_collections WHERE actor=?', (actor,)).fetchone()
            document = app.unseal(actor, library_collections.KIND, saved['document']) if saved else {'bookmarks': []}
            ids = [v['turn'] for v in document['bookmarks'] if collection == 'saved' or v['folder'] == collection]
            where += ' AND t.id IN (' + ','.join('?' for _ in ids) + ')' if ids else ' AND 0'
            args.extend(ids)
        if cursor:
            where += ' AND (t.created < ? OR (t.created = ? AND t.id < ?))'
            args.extend([cursor[0], cursor[0], cursor[1]])
        rows = c.execute('SELECT t.id,t.thread,t.status,t.created,length(t.document) AS bytes,v.document AS conversation FROM turns t JOIN conversations v ON v.actor=t.actor AND v.id=t.thread WHERE t.actor=?' + where + ' ORDER BY t.created DESC,t.id DESC LIMIT 101', args).fetchall()
        processed_bytes = 0
        for index, row in enumerate(rows[:100]):
            if index and processed_bytes + row['bytes'] > 16 * 1024 * 1024:
                previous = rows[index - 1]
                next_cursor = [previous['created'], previous['id']]
                break
            processed_bytes += row['bytes']
            raw = c.execute('SELECT document FROM turns WHERE actor=? AND id=?', (actor, row['id'])).fetchone()['document']
            doc = app.unseal(actor, row['id'], raw)
            title = app.unseal(actor, 'thread:' + row['thread'], row['conversation']).get('title', '')[:160]
            from guduu_personal.files.library_preview import entries
            generated, attachments = entries(doc, row['status'])
            files = [v['name'][:240] for v in generated]
            uploads = [v['name'][:240] for v in attachments]
            text = str(doc.get('text', ''))
            reply = str(doc.get('reply') or '') if row['status'] == 'succeeded' else ''
            haystack = '\n'.join([title, text, reply, *files, *uploads])
            matches = (bool(files or uploads or collection) and (not query or query in '\n'.join([title, *files, *uploads]).casefold())) if mode == 'files' else query in haystack.casefold()
            if matches:
                # Case folding may change offsets; find a matching original line for a bounded excerpt.
                excerpt = next((line for line in (text + '\n' + reply).splitlines() if query and query in line.casefold()), text)
                items.append({'thread': row['thread'], 'turn': row['id'], 'title': title,
                              'created': row['created'], 'excerpt': excerpt[:240], 'files': files[:6], 'uploads': uploads})
            if len(items) >= 20 or index == 99:
                if index + 1 < len(rows):next_cursor = [row['created'], row['id']]
                break
    if app.identify() != actor:
        raise app.Rejected('LOGIN_REQUIRED', 401)
    return {'personal_library': {'items': items, 'next_cursor': next_cursor, 'mode': mode}}
