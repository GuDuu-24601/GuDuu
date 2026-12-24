# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Explicit owner confirmation of a proven, unsent task-agent budget checkpoint."""
import re
from guduu_personal.privacy import privacy_http as httpx
from guduu_personal.context.reply_revision_generate import authorize
from guduu_personal.billing.subscriptions import UsageError, confirmation_audit


def handle(app, actor, body):
    action = body.get('operation')
    fields = {'action', 'generation', 'operation'}
    if action == 'confirm': fields |= {'quote_id', 'quote_revision'}
    if (set(body) != fields or action not in ('status', 'refresh', 'confirm') or
            not isinstance(body.get('generation'), str) or not re.fullmatch('[a-f0-9]{32}', body['generation'])):
        raise app.Rejected('INVALID_REQUEST')
    if action == 'confirm' and any(not isinstance(body[k],str) or not re.fullmatch('[a-f0-9]{32}',body[k]) for k in ('quote_id','quote_revision')):
        raise app.Rejected('INVALID_REQUEST')
    identity = body['generation']; aad = 'reply-revision-generation:' + identity
    with app.database() as c:
        row = c.execute('SELECT * FROM personal_reply_generations WHERE actor=? AND id=?', (actor, identity)).fetchone()
        if not row: raise app.Rejected('FORBIDDEN', 403)
        saved = app.unseal(actor, aad, row['document'])
        account = app.account(c, actor)
        original = saved.get('budget_request')
        if (not original or original.get('action') not in ('task_agent_generate','task_conversation_generate') or
                saved['receipt']['state'] != 'budget_paused' or not saved.get('budget_resume') or
                not account.get('enabled') or saved['binding'] != app.binding(account)):
            raise app.Rejected('TASK_CHANGED', 409)
        with httpx.Client(timeout=8, trust_env=False, follow_redirects=False,
                headers={'Authorization': app.request.headers.get('Authorization', '')}) as http:
            if authorize(app, http, actor, original) != saved['scope']:
                raise app.Rejected('TASK_CHANGED', 409)
        store = app.stripe_billing.store(app.ROOT)
        try:
            if action == 'confirm':
                expected=saved.get('receipt',{}).get('budget',{}).get('quote',{})
                if (body['quote_id'],body['quote_revision'])!=(expected.get('id'),expected.get('revision')):
                    raise app.Rejected('TASK_QUOTE_CHANGED',409)
                # The ledger checks the exact quote, revision, period and balance;
                # its durable approval receipt makes duplicate confirmation safe.
                store.confirm(actor, identity, body['quote_id'], body['quote_revision'],
                    audit=confirmation_audit(app.request,'task_agent_budget'))
                saved['resume_authorized'] = True
            elif action == 'refresh' and not saved.get('resume_authorized'):
                store.refresh_quote(actor, identity)
            quote = store.quote(actor, identity)
        except UsageError as exc:
            raise app.Rejected(str(exc), 409) from None
        if quote: saved['receipt']['budget']['quote'] = quote
        changed = c.execute('UPDATE personal_reply_generations SET document=? WHERE actor=? AND id=? AND document=?',
            (app.seal(actor, aad, saved), actor, identity, row['document']))
        if changed.rowcount != 1: raise app.Rejected('TASK_CHANGED', 409)
    return {'agent_budget': {'generation': identity, 'quote': quote, 'confirmed': bool(saved.get('resume_authorized'))}}
