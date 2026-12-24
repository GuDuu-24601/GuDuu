# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Exact original uploads selected for an owner-confirmed Gmail draft."""
import base64
import hashlib
import re

MAX_FILES = 3
MAX_BYTES = 8 * 1024 * 1024
FIELDS = {'id', 'name', 'size', 'digest'}


def valid(items):
    return (type(items) is list and len(items) <= MAX_FILES
            and all(type(v) is dict and set(v) == FIELDS
                    and type(v['id']) is str and re.fullmatch('[a-f0-9]{32}', v['id'])
                    and type(v['digest']) is str and re.fullmatch('[a-f0-9]{64}', v['digest'])
                    and type(v['name']) is str and 0 < len(v['name']) <= 160
                    and not any(ord(c) < 32 or c in '/\\' for c in v['name'])
                    and type(v['size']) is int and 0 < v['size'] <= 4 * 1024 * 1024 for v in items)
            and len({v['id'] for v in items}) == len(items)
            and sum(v['size'] for v in items) <= MAX_BYTES)


def private_review(item):
    if item.get('privacy_reviewed') or item.get('privacy_av'):
        return True
    # Records predating the explicit marker have server-generated output names
    # and formats. Ordinary uploaded images carry a JPEG model representation.
    if item.get('name') == 'Reviewed-image.png' and item.get('kind') == 'image':
        return str(item.get('image', '')).startswith('data:image/png;base64,')
    return (item.get('name') == 'Reviewed-office.pdf' and item.get('kind') == 'text'
            and item.get('source_format') in ('docx', 'xlsx', 'pptx'))


def available(files):
    result = []
    for item in files or []:
        if type(item) is not dict or not item.get('original') or item.get('source_turn') or private_review(item):
            continue
        value = {k: item.get(k) for k in FIELDS}
        if valid([value]):
            result.append(value)
    return result


def select(ids, files):
    if type(ids) is not list or any(type(v) is not str for v in ids):
        raise ValueError('INVALID_ATTACHMENTS')
    source = {v['id']: v for v in available(files)}
    selected = [source[i] for i in ids]
    if not valid(selected):
        raise ValueError('INVALID_ATTACHMENTS')
    return selected


def load(api, c, actor, body, items):
    if not valid(items):
        raise api.Rejected('FILE_UNAVAILABLE', 409)
    result = []
    for item in items:
        row = c.execute('SELECT document FROM attachments WHERE actor=? AND thread=? AND turn_id=? AND id=?',
                        (actor, body['thread'], body['id'], item['id'])).fetchone()
        try:
            if not row:
                raise ValueError()
            value = api.unseal(actor, 'attachment:' + item['id'], row['document'])
            if private_review(value) or value.get('source_turn') or {k: value.get(k) for k in FIELDS} != item:
                raise ValueError()
            raw = base64.b64decode(value['original'], validate=True)
            if len(raw) != item['size'] or hashlib.sha256(raw).hexdigest() != item['digest']:
                raise ValueError()
        except (ValueError, TypeError, KeyError):
            raise api.Rejected('FILE_UNAVAILABLE', 409) from None
        result.append((item, raw))
    return result


def matches(raw_message, items):
    """Verify MIME originals, not a provider's filename-only attachment list."""
    from email.parser import BytesParser
    from email.policy import default
    if not valid(items) or not isinstance(raw_message, bytes) or len(raw_message) > 16 * 1024 * 1024:
        return False
    message = BytesParser(policy=default).parsebytes(raw_message)
    parts = list(message.walk())
    if len(parts) > 24 or any(p.defects for p in parts):
        return False
    actual = []
    for part in parts:
        if part.get_filename() is not None or part.get_content_disposition() == 'attachment':
            raw = part.get_payload(decode=True)
            if not isinstance(raw, bytes):
                return False
            actual.append((part.get_filename(), len(raw), hashlib.sha256(raw).hexdigest()))
    return sorted(actual) == sorted((v['name'], v['size'], v['digest']) for v in items)
