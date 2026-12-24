# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Single source for startup hints and the restricted chat ingress."""
from flask import g
from guduu_personal.catalog import launch_policy

BASE = ('send', 'new_thread', 'select_thread', 'ai_data_consent', 'capability_catalog')
# Only the exact cold-start envelopes. Missing fields and extra fields both fail.
READS = {
    'personal_ideas': {'mode': 'list'},
    'task_overview': {'cursor': None},
    'personal_library': {'mode': 'files', 'cursor': None, 'query': ''},
    'personal_library_collection': {'mode': 'read'},
}
STARTUP = (*READS, 'apple_subscription_catalog', 'goal_schedule')


def project(host, actor, account=None):
    from .multi_executor import eligible
    owner = getattr(host, 'resident_chat_actor', None)
    restricted = owner is not None
    actions = READS if restricted else STARTUP
    if restricted and owner != actor:
        actions = ()
    return dict(version=1, executor='read-v1' if actor and (actor == owner or eligible(host, actor, account or {})) else 'none',
                background=[a for a in actions if launch_policy.allowed('actions', a)])


def denial(body):
    if type(body) is not dict or type(body.get('action')) is not str:
        return 'invalid_body'
    action = body['action']
    if action in BASE:
        return None
    if action not in READS:
        return 'action_unavailable'
    expected = READS[action]
    if (type(body.get('revision')) is not str or set(body) != {'action','revision',*expected}
            or any(body[k] != v for k,v in expected.items())):
        return 'invalid_read_scope'
    return None


def guard(host):
    request = host.request
    if request.path != '/personal-ai/api/v1/chat' or request.method not in ('GET','POST'):
        raise host.Rejected('NOT_FOUND', 404)
    if request.method == 'POST':
        body = request.get_json(silent=True)
        action = body.get('action') if type(body) is dict else None
        g.chat_action = action if action in (*BASE, *STARTUP) else 'other'
        reason = denial(body)
        if reason:
            g.chat_denial = reason
            raise host.Rejected('FORBIDDEN', 403)


def labels(request):
    # Do not parse rejected origins or copy arbitrary action names into telemetry.
    if request.method != 'POST':
        return {}
    reason = getattr(g, 'chat_denial', None)
    row = {'action': getattr(g, 'chat_action', 'other')}
    if reason:
        row['denial'] = reason
    return row


def bind_executor(service, owner):
    """After operator preflight only. No activation from request or account fields."""
    if not owner or getattr(service, "read_executor", None) is not None or getattr(service, 'resident_chat_actor', None) is not None:
        raise RuntimeError('invalid executor binding')
    with service.database(readonly=True) as db:
        db.execute('SELECT actor,goal,thread,state,attempt,evidence,proof,updated FROM resident_tasks LIMIT 0')
    service.resident_chat_actor = owner
    application = service.app
    original = service.identify


    def identify():
        actor = original()
        if actor != owner:
            g.chat_denial = 'owner'
            raise service.Rejected('FORBIDDEN',403)
        if service.request.method == 'POST' and (service.request.get_json(silent=True) or {}).get('action') == 'send':
            from guduu_personal.accounts import ai_data_notice
            with service.database(readonly=True) as c:
                row = c.execute('SELECT document FROM accounts WHERE actor=?',(actor,)).fetchone()
                if not row or not ai_data_notice.accepted(service.unseal(actor,'account',row[0])):
                    g.chat_denial = 'ai_consent'
                    raise service.Rejected('FORBIDDEN',403)
        return actor


    service.identify = identify

    import resident_health
    resident_health.install(service)


    @application.before_request
    def restrict():
        guard(service)


    @application.after_request
    def mark(response):
        if response.status_code == 200 and response.is_json:
            snapshot = response.get_json()
            if isinstance(snapshot,dict) and 'thread' in snapshot and 'turns' in snapshot:
                snapshot['resident_read_version'] = 'aggregate-v1'
                response.set_data(service.app.json.dumps(snapshot))
        return response

    return application


def pump(service):
    from guduu_personal.goals import resident_tasks as tasks
    from guduu_personal.privacy import privacy_boundary
    owner = service.resident_chat_actor
    with service.database(readonly=True) as c:
        rows = c.execute("""SELECT r.goal FROM resident_tasks r JOIN personal_goal_grants g
             ON g.actor=r.actor AND g.goal=r.goal
             WHERE r.actor=? AND r.state='waiting'""",(owner,)).fetchall()
    for row in rows:
        try:
            tasks.advance(service,owner,row[0])
        except Exception as exc:
            print('goal stopped',type(exc).__name__,flush=True)
        finally:
            privacy_boundary.clear_scope()
