# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""One general agreement about how GuDuu AI uses account data.

It names every outside AI provider the platform may use, so premium models such as
Fable need no separate question. Accounts that have not answered keep working as
before on general models; the App asks before the next Main AI message.

Withdrawing switches Main AI off, which every background worker already respects.
"""
import time
import uuid

# Change this whenever a provider or the way data is used changes in an important way.
# The App then asks again.
POLICY = 'guduu-ai-20261212-v1'


def accepted(account):
    return account.get('ai_data_consent', {}).get('version') == POLICY


def projection(account):
    return {'policy_version': POLICY, 'accepted': accepted(account)}


def update(host, c, actor, account, body):
    if (set(body) != {'action', 'revision', 'accepted', 'policy_version'}
            or type(body['accepted']) is not bool):
        raise host.Rejected('INVALID_REQUEST')
    if body['policy_version'] != POLICY:
        raise host.Rejected('CHANGED', 409)
    if body['accepted']:
        # Restore only a Main AI that a withdrawal switched off, never the person's own setting.
        if account.pop('ai_data_withdrawn', False):
            account['enabled'] = True
        account.pop('fable_declined', None)
        account['ai_data_consent'] = {'version': POLICY, 'accepted_at': int(time.time())}
    else:
        if account.get('enabled'):
            account['ai_data_withdrawn'] = True
        account.update(enabled=False, ai_data_consent={}, fable_consent={})
        # A fast re-consent must not revive an earlier confirmed read before the next pump.
        from guduu_personal.chat import multi_executor
        if multi_executor.enabled(host, actor):
            c.execute('''UPDATE personal_goal_grants SET enabled=0 WHERE actor=? AND goal IN
                         (SELECT goal FROM resident_tasks WHERE actor=? AND state='waiting')''',
                      (actor, actor))
            # A completed connector read can still be waiting for an optional
            # model review. Its grant was already disabled on completion.
            c.execute("UPDATE resident_tasks SET state='blocked',updated=? WHERE actor=? AND state='waiting'",
                      (time.time(), actor))
        c.execute("UPDATE turns SET status='discarded' WHERE actor=? AND status='pending'", (actor,))
    # A request already being prepared rechecks this before it leaves the server.
    account.update(model_access_revision=uuid.uuid4().hex, revision=uuid.uuid4().hex)
    host.save(c, actor, account)
    host.ensure_thread(c, actor, account)
    return host.snapshot(c, actor)
