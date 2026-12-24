# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""The owner's live picture of the cloud browser, and their own turn on the page.

A picture is available while the reply that opened the browser runs or waits. The owner can
operate the page only while that reply waits for them with an `owner_browser_step` card;
approving the card gives the page back. Pictures and what the owner enters are passed on
and never saved, logged or shown to a model here.
"""
import re

from guduu_personal.catalog import launch_policy
from guduu_personal.search import page_render_client

KINDS = ('take', 'tap', 'text', 'key', 'scroll', 'back')


def session(doc, status):
    if status not in ('pending', 'privacy_paused'):
        return ''
    steps = [v for k, v in doc.get('authorized_read_results', {}).items() if k.startswith('browser:')]
    return '' if any(v.get('closed') for v in steps) else next((v['session'] for v in steps if v.get('session')), '')


def owner_step(doc, status):
    payload = (doc.get('privacy_review') or {}).get('payload', {}) if status == 'privacy_paused' else {}
    return payload.get('request', '') if payload.get('operation') == 'owner_browser_step' else ''


def released():
    return page_render_client.configured() and launch_policy.allowed('services', 'browser.live')


def project(doc, status):
    """For the conversation: whether there is something to watch or to do."""
    if not session(doc, status) or not released():
        return None
    return {'live': True, 'owner_step': owner_step(doc, status)}


def handle(app, actor, body):
    texts = {'action', 'revision', 'thread', 'id'} | ({'after'} if body.get('action') == 'cloud_browser_view' else {'kind', 'x', 'y', 'text'})
    if set(body) != texts or any(type(v) is not str for v in body.values()) or not released():
        raise app.Rejected('INVALID_REQUEST')
    with app.database() as c:
        row = c.execute('SELECT status,document FROM turns WHERE actor=? AND thread=? AND id=?', (actor, body['thread'], body['id'])).fetchone()
    doc = app.unseal(actor, body['id'], row['document']) if row else {}
    browser = session(doc, row['status']) if row else ''
    if not browser:
        raise app.Rejected('NOT_FOUND', 404)
    if body['action'] == 'cloud_browser_view':
        if not re.fullmatch('[0-9]{1,9}', body['after']):
            raise app.Rejected('INVALID_REQUEST')
        fields = {'after': body['after']}
    else:
        if not owner_step(doc, row['status']):
            raise app.Rejected('NOT_READY', 409)
        if body['kind'] not in KINDS or not all(re.fullmatch('[0-9]{0,4}', body[k]) for k in ('x', 'y')) or len(body['text']) > 2000:
            raise app.Rejected('INVALID_REQUEST')
        fields = {'action': body['kind'], 'x': body['x'], 'y': body['y'], 'text': body['text']}
    try:
        view = page_render_client.step(browser, 'view' if 'after' in fields else 'owner', **fields)
    except RuntimeError:
        view = {'state': 'no_picture' if 'after' in fields else 'unknown'}
    names = ('state', 'number', 'control', 'image', 'width', 'height') if 'after' in fields else ('state', 'reason')
    return {'cloud_browser': {k: view[k] for k in names if k in view}}
