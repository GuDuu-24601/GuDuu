# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Read-only retained file access without selecting or mutating the active chat."""
import base64
import hashlib
import re
from pathlib import Path


def entries(doc, status):
    generated = []
    if status == 'succeeded':
        for item in [doc] + [v for v in doc.get('file_bundle', []) if isinstance(v, dict) and v.get('state') == 'succeeded']:
            for key in ('generated_file', 'exported_pdf'):
                value = item.get(key)
                if isinstance(value, dict) and isinstance(value.get('name'), str):
                    generated.append(value)
    uploads = [v for v in doc.get('attachments', []) if isinstance(v, dict)
               and isinstance(v.get('name'), str) and not v.get('source_turn')]
    return generated[:6], uploads[:9]


def read(api, actor, body):
    if set(body) != {'action', 'revision', 'thread', 'turn', 'kind', 'index'} or body['kind'] not in ('files', 'uploads') or type(body['index']) is not int or not 0 <= body['index'] < 9 or any(type(body[k]) is not str or not re.fullmatch('[a-f0-9]{32}', body[k]) for k in ('thread', 'turn')):
        raise api.Rejected('INVALID_REQUEST')
    with api.database() as c:
        # Ownership and existence are checked together; deleted chats are unavailable.
        row = c.execute('SELECT t.document,t.status FROM turns t JOIN conversations v ON v.actor=t.actor AND v.id=t.thread WHERE t.actor=? AND t.thread=? AND t.id=?', (actor, body['thread'], body['turn'])).fetchone()
        if not row:
            raise api.Rejected('FILE_UNAVAILABLE', 404)
        doc = api.unseal(actor, body['turn'], row['document'])
        group = entries(doc, row['status'])[body['kind'] == 'uploads']
        if body['index'] >= len(group):
            raise api.Rejected('FILE_UNAVAILABLE', 404)
        item = group[body['index']]
        name, rendition = item['name'], 'original'
        try:
            if body['kind'] == 'files':
                from guduu_personal.files.generated_files import verified_bytes
                raw = verified_bytes(item)
            else:
                attachment = c.execute('SELECT document FROM attachments WHERE actor=? AND thread=? AND turn_id=? AND id=?', (actor, body['thread'], body['turn'], item['id'])).fetchone()
                if not attachment:
                    raise ValueError()
                value = api.unseal(actor, 'attachment:' + item['id'], attachment['document'])
                if value.get('source_turn') or value.get('name') != name or value.get('digest') != item.get('digest'):
                    raise ValueError()
                if value.get('original'):
                    raw = base64.b64decode(value['original'], validate=True)
                    if len(raw) != value['size'] or hashlib.sha256(raw).hexdigest() != value['digest']:
                        raise ValueError()
                elif value.get('image', '').startswith('data:image/jpeg;base64,'):
                    raw = base64.b64decode(value['image'].split(',', 1)[1], validate=True)
                    name, rendition = Path(name).stem + '.jpg', 'processed_image'
                else:
                    text = value.get('text') or '\n\n'.join(p.get('text', '') for p in value.get('pages', []))
                    if not text:
                        raise ValueError()
                    raw, name, rendition = text.encode('utf-8'), name + '.txt', 'extracted_text'
            if not 0 < len(raw) <= 4 * 1024 * 1024:
                raise ValueError()
        except (ValueError, TypeError, KeyError):
            raise api.Rejected('FILE_UNAVAILABLE', 404) from None
    if api.identify() != actor:
        raise api.Rejected('LOGIN_REQUIRED', 401)
    return {'library_download': dict(thread=body['thread'], turn=body['turn'], kind=body['kind'], index=body['index'], name=name, original_name=item['name'], rendition=rendition, size=len(raw), digest=hashlib.sha256(raw).hexdigest(), encoding='base64', content=base64.b64encode(raw).decode('ascii'))}
