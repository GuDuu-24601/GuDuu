# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Opt-in draft proposals with durable admission and nonblocking polling.

The request thread never waits for model I/O. Expired attempts are never replayed;
the metered worker may still settle a late response but cannot deliver its spec.
"""
import hashlib
import json
import os
import re
import threading
import time

from guduu_personal.privacy import privacy_http as httpx
from guduu_personal.prompts import prompt_amplifier as contract
from guduu_personal.prompts import prompt_amplifier_context as evidence
from guduu_personal.billing.usage_transport import post


SLOTS = threading.BoundedSemaphore(4)
FIELDS = {'action', 'revision', 'thread', 'id', 'draft', 'consent', 'mode',
          'ambition', 'input_kind'}
STATUS_FIELDS = {'action', 'revision', 'thread', 'id'}


def enabled():
    return os.environ.get('PERSONAL_PROMPT_AMPLIFIER') == '1'


def fingerprint(app, account):
    value = [account.get('revision'), account.get('thread'), app.binding(account),
             account.get('model_access_revision'), account.get('enabled')]
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def install(c):
    c.execute('CREATE TABLE IF NOT EXISTS prompt_amplifications ('
              'actor TEXT NOT NULL, id TEXT NOT NULL, status TEXT NOT NULL, '
              'created REAL NOT NULL, document TEXT NOT NULL, PRIMARY KEY(actor,id))')
    c.execute('CREATE INDEX IF NOT EXISTS amplifier_owner ON prompt_amplifications(actor,created)')


def _fallback(context, reason):
    result = contract.resolve(context, failure='unavailable')
    return dict(result, status='fallback', reason=reason)


def _view(saved, status):
    if saved.get('expired'):
        return {'version':contract.VERSION, 'status':'fallback', 'reason':'expired',
                'intent_spec':None, 'requires_review':False}
    context = contract.DraftContext(saved['draft'])
    if time.time() >= saved['deadline'] + 600:
        return _fallback(context, 'expired')
    if status == 'pending' and time.time() >= saved['deadline']:
        return _fallback(context, 'deadline')
    if status == 'pending':
        return dict(_fallback(context, 'pending'), status='pending')
    return saved['result']


def _valid_account(app, actor, body, account):
    if body['revision'] != account.get('revision') or body['thread'] != account.get('thread'):
        raise app.Rejected('CHANGED', 409)
    if not account.get('enabled'):
        raise app.Rejected('ACCOUNT_DISABLED', 409)


def _account(app, c, actor):
    row = c.execute('SELECT document FROM accounts WHERE actor=?', (actor,)).fetchone()
    if row is None:
        raise app.Rejected('NOT_FOUND', 404)
    return app.unseal(actor, 'account', row['document'])


def request_digest(body):
    return hashlib.sha256(json.dumps(body, sort_keys=True, ensure_ascii=True).encode()).hexdigest()


def expire(app, c, actor):
    """Lazy owner-scoped content expiry; retain tombstones to forbid replay."""
    rows = c.execute('SELECT id,document FROM prompt_amplifications '
                     'WHERE actor=? AND status!=? AND created<? LIMIT 100',
                     (actor, 'expired', time.time()-86400)).fetchall()
    for row in rows:
        aad = 'amplify:' + row['id']
        saved = app.unseal(actor, aad, row['document'])
        tombstone = {key:saved[key] for key in ('binding', 'request_digest', 'deadline')}
        tombstone['expired'] = True
        c.execute('UPDATE prompt_amplifications SET status=?,document=? WHERE actor=? AND id=?',
                  ('expired', app.seal(actor, aad, tombstone), actor, row['id']))


def redact_thread(app, c, actor, thread):
    """Delete draft content with its topic, retaining only anti-replay tombstones."""
    if not c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='prompt_amplifications'").fetchone():
        return
    rows = c.execute('SELECT id,document FROM prompt_amplifications WHERE actor=? AND status!=?',
                     (actor, 'expired')).fetchall()
    for row in rows:
        aad = 'amplify:' + row['id']
        saved = app.unseal(actor, aad, row['document'])
        request = saved.get('request', {})
        related = [request.get('thread')] + [v.get('thread',request.get('thread')) for k in ('context_turns','context_files','context_media') for v in request.get(k,[])]
        if thread not in related: continue
        tombstone = {key:saved[key] for key in ('binding', 'request_digest', 'deadline')}
        tombstone['expired'] = True
        c.execute('UPDATE prompt_amplifications SET status=?,document=? WHERE actor=? AND id=?',
                  ('expired', app.seal(actor, aad, tombstone), actor, row['id']))


def purge(app):
    """Bounded existing-worker retention pass, including removed accounts."""
    with app.database() as c:
        if not c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='prompt_amplifications'").fetchone():
            return 0
        rows = c.execute('SELECT actor,id,document FROM prompt_amplifications p '
                         'WHERE status!=? AND (created<? OR NOT EXISTS '
                         '(SELECT 1 FROM accounts a WHERE a.actor=p.actor)) ORDER BY created LIMIT 100',
                         ('expired', time.time()-86400)).fetchall()
        for row in rows:
            aad = 'amplify:' + row['id']
            saved = app.unseal(row['actor'], aad, row['document'])
            tombstone = {key:saved[key] for key in ('binding', 'request_digest', 'deadline')}
            tombstone['expired'] = True
            c.execute('UPDATE prompt_amplifications SET status=?,document=? WHERE actor=? AND id=?',
                      ('expired', app.seal(row['actor'], aad, tombstone), row['actor'], row['id']))
        return len(rows)


def history_sources(app, c, actor, body, account):
    return evidence.resolve_sources(app,c,actor,body,account)


def handle(app, actor, body):
    if body.get('action') == 'amplify_context_check':
        required={'action','revision','thread'}
        if set(body) != required | (set(body) & {'context_turns','context_files','context_local','context_media'}) or not evidence.selections(dict(body,mode='visible')):
            raise app.Rejected('INVALID_REQUEST')
        if not enabled(): raise app.Rejected('FEATURE_NOT_ENABLED',409)
        with app.database(readonly=True) as c:
            account=_account(app,c,actor)
            _valid_account(app,actor,body,account)
            evidence.resolve_sources(app,c,actor,body,account)
            return {'amplifier_context_valid':True}
    if body.get('action') == 'amplify_context':
        if set(body) not in ({'action','revision','thread'},{'action','revision','thread','media'}) or ('media' in body and body['media'] is not True): raise app.Rejected('INVALID_REQUEST')
        if not enabled(): raise app.Rejected('FEATURE_NOT_ENABLED',409)
        with app.database(readonly=True) as c:
            account = _account(app,c,actor)
            _valid_account(app,actor,body,account)
            return {'amplifier_context':{'sources':evidence.discover(app,c,actor,account,include_media=body.get('media',False))}}
    status_only = body.get('action') == 'amplify_status'
    expected = STATUS_FIELDS if status_only else FIELDS | (set(body) & {'context_turns','context_files','context_local','context_media'})
    if (set(body) != expected or body.get('action') not in ('amplify', 'amplify_status') or
            any(type(body.get(k)) is not str for k in ('revision', 'thread', 'id')) or
            not re.fullmatch('[a-f0-9]{32}', body['id'])):
        raise app.Rejected('INVALID_REQUEST')
    context = None
    if not status_only:
        if not evidence.selections(body):
            raise app.Rejected('INVALID_REQUEST')
        if (body['consent'] is not True or type(body['mode']) is not str or
                body['mode'] not in ('silent', 'visible') or
                type(body['ambition']) is not str or body['ambition'] not in contract.AMBITIONS or
                type(body['input_kind']) is not str or body['input_kind'] not in
                ('text', 'structured', 'voice_direct', 'room', 'encrypted')):
            raise app.Rejected('INVALID_REQUEST')
        try:
            context = contract.DraftContext(body['draft'],
                destination='room' if body['input_kind'] == 'room' else 'main_ai',
                encrypted=body['input_kind'] == 'encrypted',
                voice_direct=body['input_kind'] == 'voice_direct',
                structured=body['input_kind'] == 'structured')
        except (ValueError, TypeError):
            raise app.Rejected('INVALID_REQUEST') from None
    if not enabled():
        raise app.Rejected('FEATURE_NOT_ENABLED', 409)
    aad = 'amplify:' + body['id']
    acquired = False
    try:
        with app.database() as c:
            account = _account(app, c, actor)
            _valid_account(app, actor, body, account)
            install(c)
            expire(app, c, actor)
            row = c.execute('SELECT * FROM prompt_amplifications WHERE actor=? AND id=?',
                            (actor, body['id'])).fetchone()
            if row:
                saved = app.unseal(actor, aad, row['document'])
                if saved['binding'] != fingerprint(app, account):
                    raise app.Rejected('CHANGED', 409)
                if not status_only and saved['request_digest'] != request_digest(body):
                    raise app.Rejected('REQUEST_CONFLICT', 409)
                if not saved.get('expired') and history_sources(app, c, actor, saved['request'], account) != tuple(tuple(v) for v in saved.get('sources', [])):
                    raise app.Rejected('CONTEXT_CHANGED', 409)
                return {'amplification': dict(_view(saved, row['status']), id=body['id'])}
            if status_only:
                raise app.Rejected('NOT_FOUND', 404)
            if context.skip_reason:
                return {'amplification': dict(contract.resolve(context), id=body['id'])}
            if body['mode'] == 'silent' and (
                    os.environ.get('PERSONAL_PROMPT_AMPLIFIER_SILENT') != '1' or
                    body['ambition'] == 'ambitious'):
                return {'amplification': dict(_fallback(context, 'visible_review_required'), id=body['id'])}
            # Neither new IDs nor concurrent tabs may generate a burst of charges.
            recent = c.execute('SELECT id,document FROM prompt_amplifications WHERE actor=? AND created>? LIMIT 2',
                               (actor, time.time() - 10)).fetchall()
            # L2 may explicitly request standard then ambitious without waiting.
            # Same-tier retries remain throttled; at most two admissions per window.
            if len(recent) >= 2 or any(
                    app.unseal(actor, 'amplify:' + row['id'], row['document']).get('request', {}).get('ambition') == body['ambition']
                    for row in recent):
                return {'amplification': dict(_fallback(context, 'rate_limited'), id=body['id'])}
            sources = history_sources(app, c, actor, body, account)
            acquired = SLOTS.acquire(blocking=False)
            if not acquired:
                return {'amplification': dict(_fallback(context, 'busy'), id=body['id'])}
            now = time.time()
            saved = {'request': dict(body), 'request_digest':request_digest(body), 'draft': context.draft,
                     'binding': fingerprint(app, account), 'sources': sources,
                     'deadline': now + (0.8 if body['mode'] == 'silent' else 3.0)}
            c.execute('INSERT INTO prompt_amplifications VALUES (?,?,?,?,?)',
                      (actor, body['id'], 'pending', now, app.seal(actor, aad, saved)))
        # Persist dispatch intent before creating the worker. A restart leaves an
        # expiring pending receipt, never a request that is eligible for replay.
        thread = threading.Thread(target=_run, args=(app, actor, saved), daemon=True)
        try:
            thread.start()
        except RuntimeError:
            result = _fallback(context, 'worker_unavailable')
            with app.database() as c:
                c.execute('UPDATE prompt_amplifications SET status=?,document=? WHERE actor=? AND id=?',
                          ('finished', app.seal(actor, aad, dict(saved, result=result)), actor, body['id']))
            return {'amplification': dict(result, id=body['id'])}
        acquired = False  # The worker now owns the slot, including on exceptions.
        return {'amplification': dict(_view(saved, 'pending'), id=body['id'])}
    finally:
        if acquired:
            SLOTS.release()


def _run(app, actor, saved):
    settings = None
    body = saved['request']
    context = contract.DraftContext(saved['draft'], sources=tuple(tuple(v) for v in saved.get('sources', [])))
    result = _fallback(context, 'provider_failure')
    aad = 'amplify:' + body['id']

    def guard():
        if not enabled() or time.time() >= saved['deadline']:
            raise ValueError('EXPIRED')
        with app.database(readonly=True) as c:
            account = _account(app, c, actor)
            _valid_account(app, actor, body, account)
            attempt = c.execute('SELECT status FROM prompt_amplifications WHERE actor=? AND id=?',
                                (actor, body['id'])).fetchone()
            if attempt is None or attempt['status'] != 'pending':
                raise ValueError('EXPIRED')
            if history_sources(app, c, actor, body, account) != context.sources:
                raise ValueError('CONTEXT_CHANGED')
            if fingerprint(app, account) != saved['binding']:
                raise ValueError('CHANGED')
        return account

    try:
        account = guard()
        with app.database(readonly=True) as c:
            media=evidence.resolve_media(app,c,actor,body,account)
        # Reuse an existing metered purpose; no new budget or funding pool.
        settings = app.model_settings(actor, account, body['id'], task=body['id'],
                                      purpose='prompt_suggestion', text=context.draft,
                                      **({'has_images':any(v[0]=='image' for v in media),'has_video':any(v[0]=='video' for v in media),
                                          'input_bound':len(json.dumps(contract.build_messages(context,body['ambition']),ensure_ascii=False).encode())+4096+sum(80000 if v[0]=='video' else 12000 for v in media)} if media else {}))
        meter = settings.get('_meter')
        if meter is None or 'amplifier' not in settings.get('_optional_dispatch', ()):
            raise ValueError('METER_REQUIRED')
        previous = meter.before_dispatch

        def before_dispatch():
            guard()
            if previous:
                previous()

        meter.before_dispatch = before_dispatch
        guard()
        remaining = max(0.001, saved['deadline'] - time.time())
        with httpx.Client(timeout=remaining, trust_env=False, follow_redirects=False) as provider:
            messages=contract.build_messages(context, body['ambition'])
            if media:
                from guduu_personal.prompts.prompt_amplifier_media import post_media
                response=post_media(provider,settings,messages=messages,media=media,max_tokens=768)
            else:
                response = post(provider, settings, messages=messages,max_tokens=768)
        if response.status_code != 200 or len(response.content) > 50000:
            raise ValueError('INVALID_RESPONSE')
        choice = response.json()['choices'][0]
        if choice.get('finish_reason') != 'stop':
            raise ValueError('INCOMPLETE')
        guard()
        result = contract.resolve(context, choice['message']['content'], mode=body['mode'],
                                  ambition=body['ambition'])
    except Exception:
        # No exception details, provider keys or input text in logs/responses.
        pass
    finally:
        try:
            if settings is not None:
                settings.clear()
            if time.time() >= saved['deadline']:
                result = _fallback(context, 'deadline')
            with app.database() as c:
                row = c.execute('SELECT document FROM accounts WHERE actor=?', (actor,)).fetchone()
                current = app.unseal(actor, 'account', row['document']) if row else None
                if current is None or fingerprint(app, current) != saved['binding'] or not enabled():
                    result = _fallback(context, 'context_changed')
                if current is not None:
                    try:
                        if history_sources(app, c, actor, body, current) != context.sources:
                            result = _fallback(context, 'context_changed')
                    except Exception:
                        result = _fallback(context, 'context_changed')
                saved = dict(saved, result=result)
                c.execute('UPDATE prompt_amplifications SET status=?,document=? '
                          'WHERE actor=? AND id=? AND status=?',
                          ('finished', app.seal(actor, aad, saved), actor, body['id'], 'pending'))
        finally:
            SLOTS.release()
