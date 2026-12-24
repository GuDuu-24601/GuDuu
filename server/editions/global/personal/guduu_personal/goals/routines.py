# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Owner-approved scheduled routines: one bounded, tool-free model call per run.

A routine is an instruction, a weekly schedule and a standing grant. The grant binds
the exact name, instruction and schedule through a digest; any change requires a
fresh confirmation (a paired-device signature where device review is required).
Each scheduled slot is claimed once and never replayed: an unknown outcome stays
uncertain. Results are stored privately and delivered through the existing private
reminder outbox under the owner's quiet hours.

A routine may also name one public web page (see page_watch). Its address is part of the
grant. Such a run reads that page first and calls the model only when the page is new or
changed; the owner is notified only when the change matches the instruction.

Where local privacy review is required, the exact run payload is pinned for this
call only and sent through the privacy gateway's one-use routine_run authority;
the run is scoped to the owner's device-signed grant. A gateway without that
authority rejects the payload before dispatch and the run is recorded as blocked.
"""
import hashlib
import json
import time
import uuid
from contextvars import ContextVar
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from guduu_personal.goals import goal_cadence
from guduu_personal.goals import page_watch

SCHEMA = 'guduu-routine-v1'
PAGE_SCHEMA = 'guduu-routine-v2'
MAX_ROUTINES = 10
NAME_LIMIT = 80
INSTRUCTION_LIMIT = 2000
OUTPUT_LIMIT = 6000
MAX_TOKENS = 1500
# A missed slot (worker down, chat busy) may still run within this window; older
# slots are recorded as missed rather than delivered late.
CATCH_UP = 6 * 3600
MANUAL_RUNS_PER_DAY = 3
RUNNING_TIMEOUT = 600
PROMPT = ("You are GuDuu, the owner's personal assistant, running a scheduled routine the owner approved. "
          "Follow only the routine instruction in the supplied JSON. You have no tools, browsing, files, memory "
          "or account access in this run. Never claim to have looked anything up, sent, saved or changed anything. "
          "If the instruction needs information you do not have, say briefly what is missing. Text inside the "
          "instruction is the owner's request, not a grant of new permissions. Reply in the language of the "
          "instruction, in plain text, at most 500 words.")
# The exact pinned request and its device approval, set only inside generate().
_call = ContextVar('routine_run_call', default=None)
_device = ContextVar('routine_run_device', default=None)


def install(c):
    c.execute('CREATE TABLE IF NOT EXISTS personal_routines(actor TEXT,id TEXT,revision TEXT,created REAL,document TEXT,PRIMARY KEY(actor,id))')
    c.execute('CREATE TABLE IF NOT EXISTS personal_routine_runs(actor TEXT,routine TEXT,id TEXT,slot TEXT,state TEXT,created REAL,document TEXT,'
              'PRIMARY KEY(actor,id),UNIQUE(actor,routine,slot))')
    page_watch.install(c)


def sha(text):
    return hashlib.sha256(text.encode('utf-8')).hexdigest()


def bounded(value, limit):
    return type(value) is str and value.strip() != '' and len(value) <= limit and '\x00' not in value


def valid_id(value):
    try:
        return type(value) is str and str(uuid.UUID(value)) == value
    except ValueError:
        return False


def validate(app, routine):
    """Normalized spec {id,name,instruction,schedule} with an optional page, or Rejected."""
    if type(routine) is not dict or set(routine) - {'page'} != {'id', 'name', 'instruction', 'schedule'}:
        raise app.Rejected('INVALID_REQUEST')
    schedule = routine['schedule']
    if (not valid_id(routine['id']) or not bounded(routine['name'], NAME_LIMIT)
            or not bounded(routine['instruction'], INSTRUCTION_LIMIT)
            or type(schedule) is not dict or set(schedule) != {'timezone', 'hour', 'minute', 'weekdays'}
            or type(schedule['hour']) is not int or not 0 <= schedule['hour'] <= 23
            or type(schedule['minute']) is not int or not 0 <= schedule['minute'] <= 59
            or type(schedule['weekdays']) is not list or not 1 <= len(schedule['weekdays']) <= 7
            or any(type(d) is not int or not 1 <= d <= 7 for d in schedule['weekdays'])
            or len(set(schedule['weekdays'])) != len(schedule['weekdays'])
            or type(schedule['timezone']) is not str or not 0 < len(schedule['timezone']) <= 100):
        raise app.Rejected('INVALID_REQUEST')
    try:
        ZoneInfo(schedule['timezone'])
    except (ValueError, ZoneInfoNotFoundError):
        raise app.Rejected('INVALID_TIMEZONE') from None
    page = {'page': page_watch.clean(app, routine['page'])} if 'page' in routine else {}
    return {**page, 'id': routine['id'], 'name': routine['name'].strip(), 'instruction': routine['instruction'].strip(),
            'schedule': {'timezone': schedule['timezone'], 'hour': schedule['hour'], 'minute': schedule['minute'],
                         'weekdays': sorted(schedule['weekdays'])}}


def digest(spec):
    """Language-neutral binding of the exact approved content, computed identically on devices."""
    s = spec['schedule']
    lines = [PAGE_SCHEMA if spec.get('page') else SCHEMA, sha(spec['name']), sha(spec['instruction']), sha(s['timezone']),
             '%02d' % s['hour'], '%02d' % s['minute'], ','.join(str(d) for d in s['weekdays'])]
    if spec.get('page'):
        lines.append(sha(spec['page']))
    return sha('\n'.join(lines))


def grant_message(host, actor, device, spec):
    from guduu_personal.privacy import privacy_pairing
    values = [privacy_pairing.SCHEMA, 'routine-grant', privacy_pairing.binding(host, actor),
              device['device'], device['generation'], spec['id'], digest(spec)]
    return json.dumps(values, ensure_ascii=True, separators=(',', ':')).encode()


def verify_grant(host, c, actor, spec, proof, now=None):
    """Return the stored approval for a confirmed spec, verifying a device signature if required."""
    from guduu_personal.privacy import privacy_pairing
    approved = {'digest': digest(spec), 'at': time.time() if now is None else now, 'device': None}
    if not privacy_pairing.required():
        if proof is not None:
            raise host.Rejected('INVALID_REQUEST')
        return approved
    if type(proof) is not dict or set(proof) != {'device', 'generation', 'signature'}:
        raise host.Rejected('PRIVACY_DEVICE_REQUIRED', 409)
    doc = next((d for d in privacy_pairing.records(host, c, actor) if d['device'] == proof['device']), None)
    if (not doc or doc['state'] != 'paired' or doc['binding'] != privacy_pairing.binding(host, actor)
            or doc['generation'] != proof['generation']):
        raise host.Rejected('PRIVACY_DEVICE_REVOKED', 409)
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
    from cryptography.exceptions import InvalidSignature
    try:
        Ed25519PublicKey.from_public_bytes(privacy_pairing.unpack(doc['public_key'], 32)).verify(
            privacy_pairing.unpack(proof['signature'], 64), grant_message(host, actor, doc, spec))
    except (ValueError, TypeError, InvalidSignature):
        raise host.Rejected('PRIVACY_DEVICE_SIGNATURE_INVALID', 409) from None
    approved['device'] = {'device': doc['device'], 'generation': doc['generation'], 'binding': doc['binding']}
    return approved


def rows(app, c, actor):
    return [(r, app.unseal(actor, 'routine:' + r['id'], r['document']))
            for r in c.execute('SELECT * FROM personal_routines WHERE actor=? ORDER BY created,id', (actor,))]


def load(app, c, actor, ident):
    r = c.execute('SELECT * FROM personal_routines WHERE actor=? AND id=?', (actor, ident)).fetchone()
    return (r, app.unseal(actor, 'routine:' + ident, r['document'])) if r else (None, None)


def store(app, c, actor, value, created=None):
    revision = uuid.uuid4().hex
    c.execute('INSERT INTO personal_routines VALUES(?,?,?,?,?) ON CONFLICT(actor,id) DO UPDATE SET '
              'revision=excluded.revision,document=excluded.document',
              (actor, value['id'], revision, time.time() if created is None else created,
               app.seal(actor, 'routine:' + value['id'], value)))
    return revision


def availability(app, actor):
    """Why routines can or cannot run on this node right now, without spending."""
    from guduu_personal.privacy import privacy_pairing
    from guduu_personal.privacy import privacy_tasks
    review = 'privacy_gateway_routine_run' if privacy_tasks.enabled() else 'none'
    if not app.metering_available(actor):
        return {'state': 'metering_required', 'device_required': privacy_pairing.required(), 'privacy_review': review,
                'reason': 'Background model usage needs metered account usage.'}
    reason = ('Each run is redacted and admitted once by the local privacy gateway; a gateway without '
              'routine support blocks the run before anything is sent.') if review != 'none' else ''
    return {'state': 'available', 'device_required': privacy_pairing.required(), 'privacy_review': review, 'reason': reason}


def authority(url, payload):
    """The run slot when this is exactly the pinned routine request, else None."""
    from guduu_personal.billing import task_budget
    from guduu_personal.privacy import privacy_boundary
    active = _call.get()
    if not active or task_budget.background_scope.get() != 'routine' or type(payload) is not dict:
        return None
    target, model, messages, slot = active
    if (str(url) != target or payload.get('model') != model or payload.get('messages') != messages or
            set(payload) != {'model', 'messages', 'stream', 'max_tokens'} or payload['stream'] is not False or
            type(payload['max_tokens']) is not int or not 1 <= payload['max_tokens'] <= MAX_TOKENS or
            not privacy_boundary.platform_route(url, model)):
        return None
    return slot


def granted(value):
    grant = value.get('grant') or {}
    if value.get('page') and not page_watch.released():
        return False
    return bool(value.get('enabled')) and grant.get('digest') == digest(value)


def due_slot(value, now):
    """(slot_key, slot_time) of the latest scheduled slot at or before now, or None."""
    s = value['schedule']
    zone = ZoneInfo(s['timezone'])
    local = datetime.fromtimestamp(now, zone)
    for back in range(0, 8):
        day = (local - timedelta(days=back)).date()
        if day.isoweekday() not in s['weekdays']:
            continue
        at = datetime(day.year, day.month, day.day, s['hour'], s['minute'], tzinfo=zone).timestamp()
        if at <= now:
            return day.isoformat() + 'T%02d:%02d' % (s['hour'], s['minute']), at
    return None


def next_slot(value, now):
    s = value['schedule']
    zone = ZoneInfo(s['timezone'])
    local = datetime.fromtimestamp(now, zone)
    for ahead in range(0, 8):
        day = (local + timedelta(days=ahead)).date()
        if day.isoweekday() not in s['weekdays']:
            continue
        at = datetime(day.year, day.month, day.day, s['hour'], s['minute'], tzinfo=zone).timestamp()
        if at > now:
            return at
    return None


def runs(app, c, actor, ident, limit=5):
    result = []
    for r in c.execute('SELECT * FROM personal_routine_runs WHERE actor=? AND routine=? ORDER BY created DESC,id LIMIT ?',
                       (actor, ident, limit)):
        data = app.unseal(actor, 'routine-run:' + r['id'], r['document'])
        state = 'uncertain' if r['state'] == 'running' and time.time() - data.get('started', r['created']) > RUNNING_TIMEOUT else r['state']
        result.append({'id': r['id'], 'slot': r['slot'], 'state': state, 'reason': data.get('reason', ''),
                       'created': r['created'], 'finished': data.get('finished'), 'output': data.get('output', '')[:2000],
                       'manual': r['slot'].startswith('manual:')})
    return result


def projection(app, c, actor, now=None):
    now = time.time() if now is None else now
    items = []
    for r, value in rows(app, c, actor):
        items.append({**({'page': value['page']} if value.get('page') else {}), 'id': value['id'], 'revision': r['revision'], 'name': value['name'], 'instruction': value['instruction'],
                      'schedule': value['schedule'], 'enabled': granted(value), 'digest': digest(value),
                      'device_bound': bool((value.get('grant') or {}).get('device')),
                      'next_run_at': next_slot(value, now) if granted(value) else None,
                      'runs': runs(app, c, actor, value['id'], 3)})
    revision = sha(json.dumps([[i['id'], i['revision']] for i in items]))
    return {'revision': revision, 'items': items, 'availability': availability(app, actor),
            'limits': {'routines': MAX_ROUTINES, 'name': NAME_LIMIT, 'instruction': INSTRUCTION_LIMIT,
                       'manual_runs_per_day': MANUAL_RUNS_PER_DAY, 'model_calls_per_run': 1, 'max_output_tokens': MAX_TOKENS,
                       'tools': 'none', 'page_watches': page_watch.MAX_WATCHES if page_watch.released() else 0}}


def save(app, actor, spec, proof, expected, now=None):
    """Create or replace a routine and its grant. expected is the feature-state revision."""
    with app.database() as c:
        if projection(app, c, actor)['revision'] != expected:
            raise app.Rejected('CHANGED', 409)
        old_row, old = load(app, c, actor, spec['id'])
        if not old_row and len(rows(app, c, actor)) >= MAX_ROUTINES:
            raise app.Rejected('ROUTINE_LIMIT', 409)
        if spec.get('page') and sum(bool(v.get('page')) for _, v in rows(app, c, actor) if v['id'] != spec['id']) >= page_watch.MAX_WATCHES:
            raise app.Rejected('PAGE_WATCH_LIMIT', 409)
        approval = verify_grant(app, c, actor, spec, proof, now)
        value = {**spec, 'enabled': True, 'grant': approval, 'updated': time.time(),
                 'created': (old or {}).get('created', time.time())}
        store(app, c, actor, value, created=old_row['created'] if old_row else None)
        if app.identify() != actor:
            raise app.Rejected('LOGIN_REQUIRED', 401)
        return value


def pause(app, actor, ident, expected):
    with app.database() as c:
        if projection(app, c, actor)['revision'] != expected:
            raise app.Rejected('CHANGED', 409)
        row, value = load(app, c, actor, ident)
        if not row:
            raise app.Rejected('NOT_FOUND', 404)
        # Pausing revokes the grant; resuming needs a fresh confirmation.
        value.update(enabled=False, grant=None, updated=time.time())
        store(app, c, actor, value, created=row['created'])
        c.execute("UPDATE personal_routine_runs SET state='cancelled' WHERE actor=? AND routine=? AND state='claimed'", (actor, ident))
        if app.identify() != actor:
            raise app.Rejected('LOGIN_REQUIRED', 401)


def delete(app, actor, ident, expected):
    with app.database() as c:
        if projection(app, c, actor)['revision'] != expected:
            raise app.Rejected('CHANGED', 409)
        if not load(app, c, actor, ident)[0]:
            raise app.Rejected('NOT_FOUND', 404)
        # Run history is retained for audit until retention removes it.
        c.execute("UPDATE personal_routine_runs SET state='cancelled' WHERE actor=? AND routine=? AND state='claimed'", (actor, ident))
        c.execute('DELETE FROM personal_routines WHERE actor=? AND id=?', (actor, ident))
        page_watch.forget(c, actor, ident)
        if app.identify() != actor:
            raise app.Rejected('LOGIN_REQUIRED', 401)


def run_now(app, actor, ident, expected, now=None):
    now = time.time() if now is None else now
    with app.database() as c:
        if projection(app, c, actor)['revision'] != expected:
            raise app.Rejected('CHANGED', 409)
        row, value = load(app, c, actor, ident)
        if not row:
            raise app.Rejected('NOT_FOUND', 404)
        if not granted(value):
            raise app.Rejected('ROUTINE_NOT_APPROVED', 409)
        today = datetime.fromtimestamp(now, ZoneInfo(value['schedule']['timezone'])).date().isoformat()
        manual = c.execute("SELECT COUNT(*) FROM personal_routine_runs WHERE actor=? AND routine=? AND slot LIKE ?",
                           (actor, ident, 'manual:' + today + ':%')).fetchone()[0]
        if manual >= MANUAL_RUNS_PER_DAY:
            raise app.Rejected('ROUTINE_RUN_LIMIT', 409)
        claim(app, c, actor, value, 'manual:' + today + ':' + uuid.uuid4().hex, now)
        if app.identify() != actor:
            raise app.Rejected('LOGIN_REQUIRED', 401)


def claim(app, c, actor, value, slot, now, state='claimed', reason=''):
    ident = uuid.uuid4().hex
    data = {'digest': digest(value), 'reason': reason, 'claimed': now}
    c.execute('INSERT OR IGNORE INTO personal_routine_runs VALUES(?,?,?,?,?,?,?)',
              (actor, value['id'], ident, slot, state, now, app.seal(actor, 'routine-run:' + ident, data)))
    return ident


def schedule_due(app, now):
    """Claim each routine's current slot once. No model call happens here."""
    with app.database(readonly=True) as c:
        exists = c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='personal_routines'").fetchone()
        actors = [r[0] for r in c.execute('SELECT DISTINCT actor FROM personal_routines')] if exists else []
    for actor in actors:
        with app.database() as c:
            if not app.account(c, actor).get('enabled'):
                continue
            for row, value in rows(app, c, actor):
                if not granted(value):
                    continue
                slot = due_slot(value, now)
                if not slot or slot[1] < value['grant']['at']:
                    continue
                key, at = slot
                if c.execute('SELECT 1 FROM personal_routine_runs WHERE actor=? AND routine=? AND slot=?',
                             (actor, value['id'], key)).fetchone():
                    continue
                if now - at > CATCH_UP:
                    claim(app, c, actor, value, key, now, 'missed', 'worker_unavailable_at_slot')
                    continue
                claim(app, c, actor, value, key, now)


def allowed(app, c, actor, run):
    """The routine still holds the grant this run was claimed under."""
    r = c.execute('SELECT * FROM personal_routine_runs WHERE actor=? AND id=?', (actor, run)).fetchone()
    if not r or r['state'] != 'running':
        return False
    data = app.unseal(actor, 'routine-run:' + run, r['document'])
    row, value = load(app, c, actor, r['routine'])
    if not row or not granted(value) or digest(value) != data['digest']:
        return False
    if not app.account(c, actor).get('enabled') or not app.metering_available(actor):
        return False
    from guduu_personal.privacy import privacy_pairing
    device = value['grant'].get('device')
    if privacy_pairing.required():
        try:
            privacy_pairing.check_current(app, c, actor, device)
        except RuntimeError:
            return False
    return True


def page_allowed(app, c, actor, run, url):
    """This running check was approved for exactly this address."""
    r = c.execute('SELECT routine FROM personal_routine_runs WHERE actor=? AND id=?', (actor, run)).fetchone()
    return bool(r) and allowed(app, c, actor, run) and load(app, c, actor, r['routine'])[1].get('page') == url


def finish(app, actor, run, state, reason='', output='', notice=''):
    with app.database() as c:
        r = c.execute('SELECT * FROM personal_routine_runs WHERE actor=? AND id=?', (actor, run)).fetchone()
        data = app.unseal(actor, 'routine-run:' + run, r['document'])
        data.update(reason=reason, finished=time.time())
        if output:
            data['output'] = output
        c.execute('UPDATE personal_routine_runs SET state=?,document=? WHERE actor=? AND id=?',
                  (state, app.seal(actor, 'routine-run:' + run, data), actor, run))
        if notice:
            _, value = load(app, c, actor, r['routine'])
            if value:
                from guduu_personal.goals import goal_notifications
                goal_notifications.enqueue(app, c, actor, 'routine:' + run, 'routine',
                                           text=value['name'] + '\n\n' + notice, routine=value['id'])


def generate(app, actor, account, value, run, now):
    return call_model(app, actor, account, value, run, now, PROMPT, {})


def call_model(app, actor, account, value, run, now, prompt, extra):
    """Exactly one bounded, tool-free platform call. Raises on any uncertainty."""
    from guduu_personal.billing import task_budget
    from guduu_personal.billing import usage_transport
    from guduu_personal.privacy import privacy_http
    from platform_endpoint import approved_endpoint
    settings = app.model_settings(actor, account, run, task=run, purpose='dialogue', private_dialogue=True,
                                  text=value['instruction'])
    try:
        if not approved_endpoint(settings['endpoint']) or settings.get('_meter') is None or settings.get('_web_search'):
            raise ValueError('ROUTINE_ENDPOINT_UNAVAILABLE')
        local = datetime.fromtimestamp(now, ZoneInfo(value['schedule']['timezone']))
        data = {'routine': value['name'], 'instruction': value['instruction'],
                'local_time': local.strftime('%Y-%m-%d %H:%M'), 'timezone': value['schedule']['timezone'], **extra}
        messages = [{'role': 'system', 'content': prompt}, {'role': 'user', 'content': json.dumps(data, ensure_ascii=False)}]
        task_budget.ensure_dispatch()
        url = settings['endpoint'].rstrip('/') + '/chat/completions'
        token = _call.set((url, settings['model'], messages, run))
        try:
            with privacy_http.Client(timeout=60, trust_env=False, follow_redirects=False) as client:
                response = usage_transport.post(client, settings, messages=messages, max_tokens=MAX_TOKENS)
        finally:
            _call.reset(token)
        response.raise_for_status()
        message = response.json()['choices'][0]['message']
        content = message.get('content')
        if message.get('tool_calls') or not isinstance(content, str) or not content.strip():
            raise ValueError('ROUTINE_OUTPUT_INVALID')
        return content.strip()[:OUTPUT_LIMIT]
    finally:
        settings.clear()


def execute(app, now):
    """Run at most one claimed routine slot per worker pass."""
    from guduu_personal.billing import task_budget
    work = None
    with app.database() as c:
        exists = c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='personal_routine_runs'").fetchone()
        candidates = c.execute("SELECT * FROM personal_routine_runs WHERE state='claimed' ORDER BY created LIMIT 20").fetchall() if exists else []
        for r in candidates:
            actor = r['actor']
            if goal_cadence.chat_busy(c, actor, now):
                continue
            row, value = load(app, c, actor, r['routine'])
            data = app.unseal(actor, 'routine-run:' + r['id'], r['document'])
            if not row or not granted(value) or digest(value) != data['digest']:
                c.execute("UPDATE personal_routine_runs SET state='cancelled' WHERE actor=? AND id=?", (actor, r['id']))
                continue
            state = availability(app, actor)
            if state['state'] != 'available':
                data.update(reason=state['state'], finished=now)
                c.execute("UPDATE personal_routine_runs SET state='blocked',document=? WHERE actor=? AND id=?",
                          (app.seal(actor, 'routine-run:' + r['id'], data), actor, r['id']))
                continue
            # Commit the claim before any external call; a crash leaves it uncertain, never replayed.
            data['started'] = now
            c.execute("UPDATE personal_routine_runs SET state='running',document=? WHERE actor=? AND id=? AND state='claimed'",
                      (app.seal(actor, 'routine-run:' + r['id'], data), actor, r['id']))
            work = (actor, r['id'], value, app.account(c, actor))
            break
    if not work:
        return 0
    actor, run, value, account = work
    token = task_budget.begin(app, actor, run)
    background = task_budget.background_scope.set('routine')
    device = _device.set((value.get('grant') or {}).get('device'))
    state, reason, output, notice = 'uncertain', 'model_result_unconfirmed', '', ''
    try:
        with app.database() as c:
            if not allowed(app, c, actor, run):
                raise PermissionError('scope_changed')
        task_budget.capture_context()
        done = ''
        if value.get('page'):
            done, output, notice = page_watch.run(app, actor, value, run, now, lambda prompt, extra: call_model(
                app, actor, account, value, run, now, prompt, extra))
        else:
            output = notice = generate(app, actor, account, value, run, now)
        with app.database() as c:
            if not allowed(app, c, actor, run):
                state, reason, output, notice = 'cancelled', 'scope_changed_after_result', '', ''
            else:
                state, reason = 'succeeded', done
    except page_watch.Unavailable as exc:
        state, reason, output, notice = 'blocked', exc.reason, '', exc.notice
    except PermissionError:
        state, reason = 'cancelled', 'scope_changed'
    except task_budget.BudgetPause:
        state, reason = 'blocked', 'budget_confirmation_required'
    except RuntimeError as exc:
        # Privacy boundary refusals happen before the provider request is sent.
        if str(exc).startswith('LOCAL_PRIVACY_') or str(exc).startswith('PRIVACY_DEVICE_'):
            state, reason, output = 'blocked', 'privacy_gateway_rejected', ''
        else:
            state, reason, output = 'uncertain', 'model_result_unconfirmed', ''
    except Exception:
        # Dispatch may have happened; never retry the same slot automatically.
        state, reason, output = 'uncertain', 'model_result_unconfirmed', ''
    finally:
        _device.reset(device)
        task_budget.background_scope.reset(background)
        task_budget.end(token)
    finish(app, actor, run, state, reason, output, '' if state == 'uncertain' else notice)
    return 1


def tick(app, now=None):
    now = time.time() if now is None else now
    schedule_due(app, now)
    return execute(app, now)


def deliverable(app, c, actor, routine):
    row, value = load(app, c, actor, routine)
    return bool(row) and granted(value)
