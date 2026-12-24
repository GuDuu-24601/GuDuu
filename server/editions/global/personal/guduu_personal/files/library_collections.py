# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Encrypted actor-scoped collection snapshots with compare-and-swap writes.

No model calls, task execution, quota changes or file-byte copies. Source access
is rechecked against retained actor-owned conversations on every read/write.
"""
import re
import uuid

KIND = 'library-collection:v1'
MAX_FOLDERS, MAX_BOOKMARKS = 50, 500


def install(c):
    c.execute('CREATE TABLE IF NOT EXISTS library_collections ('
              'actor TEXT PRIMARY KEY, revision TEXT NOT NULL, document TEXT NOT NULL)')


def identifier(value):
    return type(value) is str and re.fullmatch(r'[a-f0-9]{32}', value) is not None


def validate(app, body):
    mode = body.get('mode')
    keys = {'action', 'revision', 'mode'} | ({'folders', 'bookmarks'} if mode == 'write' else set())
    if mode not in ('read', 'write') or set(body) != keys or type(body.get('revision')) is not str:
        raise app.Rejected('INVALID_REQUEST')
    if mode == 'read': return None
    folders, bookmarks = body['folders'], body['bookmarks']
    if type(folders) is not list or type(bookmarks) is not list or len(folders) > MAX_FOLDERS or len(bookmarks) > MAX_BOOKMARKS:
        raise app.Rejected('LIBRARY_COLLECTION_LIMIT')
    ids, names, turns = set(), set(), set()
    normalized_folders, normalized_bookmarks = [], []
    for folder in folders:
        if type(folder) is not dict or set(folder) != {'id', 'name'} or not identifier(folder['id']) or type(folder['name']) is not str:
            raise app.Rejected('INVALID_REQUEST')
        name = folder['name'].strip()
        if not 1 <= len(name) <= 80 or any(ord(char) < 32 for char in name) or folder['id'] in ids or name.casefold() in names:
            raise app.Rejected('INVALID_REQUEST')
        ids.add(folder['id']); names.add(name.casefold())
        normalized_folders.append({'id': folder['id'], 'name': name})
    for bookmark in bookmarks:
        if type(bookmark) is not dict or set(bookmark) != {'turn', 'folder'} or not identifier(bookmark['turn']) or type(bookmark['folder']) is not str:
            raise app.Rejected('INVALID_REQUEST')
        if bookmark['turn'] in turns or (bookmark['folder'] and bookmark['folder'] not in ids):
            raise app.Rejected('INVALID_REQUEST')
        turns.add(bookmark['turn'])
        normalized_bookmarks.append({'turn': bookmark['turn'], 'folder': bookmark['folder']})
    return {'folders': sorted(normalized_folders, key=lambda v: v['id']),
            'bookmarks': sorted(normalized_bookmarks, key=lambda v: v['turn'])}


def accessible(c, actor, turn):
    return c.execute('SELECT 1 FROM turns t JOIN conversations v ON v.actor=t.actor AND v.id=t.thread '
                     'WHERE t.actor=? AND t.id=?', (actor, turn)).fetchone() is not None


def handle(app, actor, body):
    if body.get('action') != 'personal_library_collection': raise app.Rejected('INVALID_REQUEST')
    proposed = validate(app, body)
    restricted = proposed is None and getattr(app, 'resident_chat_actor', None) == actor
    with (app.database(readonly=True) if restricted else app.database()) as c:
        row = c.execute('SELECT revision,document FROM library_collections WHERE actor=?', (actor,)).fetchone()
        revision = row['revision'] if row else ''
        saved = app.unseal(actor, KIND, row['document']) if row else {'folders': [], 'bookmarks': []}
        if proposed is not None:
            if any(not accessible(c, actor, entry['turn']) for entry in proposed['bookmarks']):
                raise app.Rejected('LIBRARY_RESOURCE_UNAVAILABLE', 404)
            # An identical retry never creates another revision. Any different
            # stale snapshot is rejected rather than overwriting newer edits.
            if proposed != saved:
                if body['revision'] != revision: raise app.Rejected('CHANGED', 409)
                revision = uuid.uuid4().hex
                saved = proposed
                c.execute('INSERT INTO library_collections(actor,revision,document) VALUES (?,?,?) '
                          'ON CONFLICT(actor) DO UPDATE SET revision=excluded.revision,document=excluded.document',
                          (actor, revision, app.seal(actor, KIND, saved)))
        visible = [entry for entry in saved['bookmarks'] if accessible(c, actor, entry['turn'])]
        # Checked before transaction commit, including writes.
        if app.identify() != actor: raise app.Rejected('LOGIN_REQUIRED', 401)
        return {'library_collection': {'revision': revision, 'folders': saved['folders'], 'bookmarks': visible,
                                        'limits': {'folders': MAX_FOLDERS, 'bookmarks': MAX_BOOKMARKS}}}
