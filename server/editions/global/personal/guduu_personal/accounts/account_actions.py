# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Account preference writes inside the caller-owned transaction.

The route retains authentication, natural-memory gating and revision order.
Readback failures roll back changes together with pending-turn invalidation.
"""
import unicodedata
import uuid
from guduu_personal.discovery import feed_interests
from guduu_personal.accounts import personal_rules
from guduu_personal.accounts import personalization
from guduu_personal.catalog import skills

ACTIONS = frozenset({'standing_rule_update', 'standing_rule_toggle',
    'personalization_save', 'interest_preferences', 'interest_accept',
    'interest_reject', 'rules_save', 'name'})


def supports(action):
    return type(action) is str and (action in ACTIONS or action.startswith('skill_'))


def handle(app, c, actor, a, body):
    action = body.get('action')
    if not supports(action):
        raise app.Rejected('INVALID_REQUEST')
    if body.get('revision') != a['revision']:
        raise app.Rejected('CHANGED', 409)
    if str(action).startswith('skill_'):
        try:
            if action=='skill_draft':
                if set(body)!={'action','revision','turn'} or type(body['turn'])!=str:raise ValueError()
                row=c.execute('SELECT * FROM turns WHERE actor=? AND thread=? AND id=?',(actor,a['thread'],body['turn'])).fetchone()
                if not row:raise ValueError()
                skills.draft(a,dict(app.unseal(actor,row['id'],row['document']),status=row['status']))
            else:skills.mutate(a,body)
        except ValueError:raise app.Rejected('INVALID_REQUEST') from None
        c.execute("UPDATE turns SET status='discarded' WHERE actor=? AND status='pending'",(actor,))
        app.save(c,actor,a);return app.snapshot(c,actor)
    if action in ('standing_rule_update','standing_rule_toggle'):
        required={'action','revision','id'}|({'content'} if action=='standing_rule_update' else {'enabled'})
        if set(body)!=required or type(body['id'])!=str:raise app.Rejected('INVALID_REQUEST')
        if action=='standing_rule_toggle' and type(body['enabled'])!=bool:raise app.Rejected('INVALID_REQUEST')
        op={'action':'update' if action=='standing_rule_update' else 'enable' if body['enabled'] else 'disable','id':body['id'],'content':body.get('content',''),'evidence':''}
        try:personal_rules.apply(a,op)
        except ValueError:raise app.Rejected('INVALID_REQUEST') from None
        c.execute("UPDATE turns SET status='discarded' WHERE actor=? AND status='pending'",(actor,))
        app.save(c,actor,a);return app.snapshot(c,actor)
    if action=='personalization_save':
        if set(body)!={'action','revision','section','value'}:raise app.Rejected('INVALID_REQUEST')
        if c.execute("SELECT 1 FROM turns WHERE actor=? AND status='pending'",(actor,)).fetchone():raise app.Rejected('NOT_READY',409)
        try:changed=personalization.update(a,body['section'],body['value'])
        except (ValueError,TypeError):raise app.Rejected('INVALID_REQUEST') from None
        if changed:app.save(c,actor,a)
        return app.snapshot(c,actor)
    if action in ('interest_preferences','interest_accept','interest_reject'):
        if c.execute("SELECT 1 FROM turns WHERE actor=? AND status='pending'",(actor,)).fetchone():raise app.Rejected('NOT_READY',409)
        try:feed_interests.mutate(a,body)
        except (ValueError,TypeError,KeyError):raise app.Rejected('INVALID_REQUEST') from None
        app.save(c,actor,a);return app.snapshot(c,actor)
    if action=='rules_save':
        if set(body)!={'action','revision','enabled','text'} or type(body['enabled'])!=bool or type(body['text'])!=str or len(body['text'])>2000:raise app.Rejected('INVALID_REQUEST')
        rules={'enabled':body['enabled'],'text':body['text'].strip()}
        if rules['enabled'] and not rules['text']:raise app.Rejected('INVALID_REQUEST')
        if rules!=a.get('personal_rules',{'enabled':False,'text':''}):
            a.update(personal_rules=rules,rules_revision=a.get('rules_revision',0)+1,revision=uuid.uuid4().hex)
            c.execute("UPDATE turns SET status='discarded' WHERE actor=? AND status='pending'",(actor,))
            app.save(c,actor,a)
        return app.snapshot(c,actor)
    if action=='name':
        if set(body)!={'action','revision','name'} or type(body['name'])!=str:raise app.Rejected('INVALID_REQUEST')
        name=unicodedata.normalize('NFC',body['name'].strip())
        if not 1<=len(name)<=32 or any(not (unicodedata.category(ch)[0] in 'LNM' or ch in ' ._-') for ch in name):raise app.Rejected('INVALID_SETTINGS')
        if c.execute("SELECT 1 FROM turns WHERE actor=? AND status='pending'",(actor,)).fetchone():raise app.Rejected('CHANGED',409)
        a.update(name=name,revision=uuid.uuid4().hex);app.save(c,actor,a)
        return app.snapshot(c,actor)
