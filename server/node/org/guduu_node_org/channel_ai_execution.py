# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Explicit plan confirmation driving existing durable document steps.

No model-generated action is executed here. Confirmation names an exact saved
turn and digest. Each continuation is bounded, member-checked and non-replaying.
"""
import json
import re
import uuid
from sqlalchemy import insert, select, update
from .channel_ai_schema import turns, executions
from .channel_ai_contract import digest
from .service import OrgError


class ChannelAIExecution:
    def __init__(self, conversation, organization_runner, personal_runner, *, personal_control=None):
        self.conversation = conversation
        self.personal_control = personal_control
        self.organization_runner, self.personal_runner = organization_runner, personal_runner
        conversation.delivery_context = self.context

    def control(self, token, room, channel):
        if room != channel:return None
        if self.personal_control is None:raise OrgError('TASK_CONTROL_UNAVAILABLE',503)
        return self.personal_control(token, room)

    def require_control(self, conn, token, room, channel, turn_id):
        row = conn.execute(select(executions).where(*self.where(room,channel,turn_id))).mappings().first()
        if row and row['state'] in {'stopping','stopped','stop_unknown'}:raise OrgError('TASK_EXECUTION_STOPPED',409)
        control = self.control(token, room, channel)
        if control is None:return
        c = self.conversation
        turn = conn.execute(select(turns).where(*c.where(turns, room, channel), turns.c.id == turn_id)).mappings().one()
        if control['state'] != 'active' or c.open(turn).get('execution_control_revision') != control['revision']:
            raise OrgError('TASK_EXECUTION_STOPPED',409)

    def runner(self, room, channel):
        return self.personal_runner if room == channel else self.organization_runner

    def where(self, room, channel, turn_id):
        return (*self.conversation.where(executions, room, channel), executions.c.turn_id == turn_id)

    def plan(self, conn, token, room, channel, turn_id, plan_digest, *, resume_sequence=None):
        c = self.conversation
        snapshot = c.authority.snapshot(token, room, channel, write=True)
        row = conn.execute(select(turns).where(*c.where(turns, room, channel), turns.c.id == turn_id)).mappings().first()
        if (not row or row['status'] != 'succeeded' or row['actor'] != snapshot['actor']
                or row['binding'] != snapshot['fingerprint'] or not snapshot['manager']
                or not c.authority.visible(snapshot, json.loads(row['audience']))):
            raise OrgError('FORBIDDEN', 403)
        stored = c.open(row)
        if not c.context.matches(stored.get('context_digest'), c.context.effective(conn, room, channel, snapshot)):
            raise OrgError('TASK_CHANGED', 409)
        plan = stored.get('result', {}).get('plan')
        if not plan or plan['questions'] or digest(plan) != plan_digest:
            raise OrgError('TASK_CHANGED', 409)
        # A newly confirmed start always requires the latest plan. For an existing
        # execution, a fresh owner continuation can supersede intervening proposals.
        proposals = set()
        later_turns = select(turns).where(*c.where(turns, room, channel),
                                         turns.c.sequence > row['sequence']).order_by(turns.c.sequence)
        for later in conn.execute(later_turns).mappings():
            decision = c.open(later)
            intent = decision.get('task_intent')
            target = decision.get('semantic_target')
            if intent in {'cancel', 'stop'} and target == turn_id:
                raise OrgError('TASK_CHANGED', 409)
            if later['status'] != 'succeeded':
                continue
            if intent == 'confirm' and target in proposals:
                raise OrgError('TASK_CHANGED', 409)
            if (decision.get('result') or {}).get('plan'):
                if intent != 'plan' or resume_sequence is None or later['sequence'] >= resume_sequence:
                    raise OrgError('TASK_CHANGED', 409)
                proposals.add(later['id'])
        return snapshot, plan

    def confirm(self, token, room, channel, turn_id, plan_digest, reviewer, *, request_sequence=None):
        if (type(turn_id) is not str or not re.fullmatch('[a-f0-9]{32}', turn_id)
                or type(plan_digest) is not str or not re.fullmatch('[a-f0-9]{64}', plan_digest)
                or type(reviewer) is not str or len(reviewer) > 44):
            raise OrgError('INVALID_REQUEST')
        c = self.conversation
        runner = self.runner(room, channel)
        with c.engine.begin() as conn:
            current=c.lock(conn, room, channel)
            if request_sequence is not None and current["sequence"]!=request_sequence:raise OrgError("TASK_CHANGED",409)
            snap, plan = self.plan(conn, token, room, channel, turn_id, plan_digest)
            if room == channel:
                if reviewer != snap['actor']: raise OrgError('FORBIDDEN', 403)
            elif reviewer not in snap['members'] or (reviewer == snap['actor'] and not snap.get('self_review_allowed')):
                raise OrgError('TASK_INDEPENDENT_REVIEWER', 409)
            previous = conn.execute(select(executions).where(*self.where(room, channel, turn_id))).mappings().first()
            if previous:
                raise OrgError('CHANNEL_AI_ALREADY_CONFIRMED', 409)
            task_row = runner.tasks._row(conn, room, channel)
            turn_row = conn.execute(select(turns).where(*c.where(turns, room, channel), turns.c.id == turn_id)).mappings().one()
            stored = c.open(turn_row)
            source = stored.get('source')
            control = self.control(token, room, channel)
            if control is not None:
                if control['state'] != 'active' or turn_row['created_at'] <= control['stopped_at']:
                    raise OrgError('TASK_EXECUTION_STOPPED',409)
                stored['execution_control_revision'] = control['revision']
                conn.execute(update(turns).where(*c.where(turns, room, channel), turns.c.id == turn_id).values(document=c.seal(turn_row, stored)))
            if task_row:
                current_source = self.context(conn, token, room, channel, snap)
                if not source or source != current_source:
                    raise OrgError('CHANNEL_AI_TASK_EXISTS', 409)
                definition = json.loads(task_row['definition'])
                if definition['owner'] != snap['actor'] or definition['reviewer'] != reviewer:
                    raise OrgError('FORBIDDEN', 403)
            conn.execute(insert(executions).values(**c.values(room, channel), turn_id=turn_id,
                actor=snap['actor'], binding=snap['fingerprint'], plan_digest=plan_digest,
                state='preparing', task_revision='', plan_version='', expires_at=int(c.clock()) + 900))
        try:
            def change(action, payload):
                task = runner.tasks.read(token, room, channel)['task']
                return runner.tasks.change(token, room, channel, action, task['revision'] if task else '',
                    str(uuid.uuid5(uuid.NAMESPACE_URL, f'channel-ai:{room}:{channel}:{turn_id}:{action}')), payload)['task']
            if task_row:
                # Freeze the source revision: concurrent manual changes cannot be cancelled.
                runner.tasks.change(token, room, channel,
                    'cancel' if task_row['status'] in {'in_progress', 'in_review'} else 'reopen',
                    source['task_revision'], str(uuid.uuid5(uuid.NAMESPACE_URL, f'channel-ai-revise:{turn_id}')),
                    dict(note='Revision requested in channel AI conversation'))
                if task_row['status'] in {'in_progress', 'in_review'}:
                    change('reopen', dict(note='Apply the confirmed revision plan'))
            else:
                change('create', dict(goal=plan['goal'], acceptance=plan['acceptance'], owner=snap['actor'], reviewer=reviewer))
            task = change('edit_plan', dict(goal=plan['goal'], acceptance=plan['acceptance'],
                plan={k: plan[k] for k in ('summary', 'steps', 'questions')}))
            version = task['work_plan']['version']
            change('confirm_plan', dict(plan_version=version))
            task = change('start', dict(note=''))
            selected = runner.read(token, room, channel)
            runner.change(token, room, channel, task['revision'], '', 'start', selection_revision=selected['choice']['selection_revision'])
            # Retain the prepared run reference even if a concurrent stop makes
            # the final authorization fail. No model has been called here.
            with c.engine.begin() as conn:
                c.lock(conn, room, channel)
                conn.execute(update(executions).where(*self.where(room, channel, turn_id))
                    .values(task_revision=task['revision'], plan_version=version))
            with c.engine.begin() as conn:
                c.lock(conn, room, channel)
                live, _ = self.plan(conn, token, room, channel, turn_id, plan_digest)
                if live != snap: raise OrgError('TASK_CHANGED', 409)
                self.require_control(conn, token, room, channel, turn_id)
                conn.execute(update(executions).where(*self.where(room, channel, turn_id))
                    .values(state='ready', task_revision=task['revision'], plan_version=version))
        except Exception:
            with c.engine.begin() as conn:
                conn.execute(update(executions).where(*self.where(room, channel, turn_id), executions.c.state.notin_(['stopping','stopped','stop_unknown'])).values(state='uncertain'))
            raise
        return self.read(token, room, channel, turn_id)

    def read(self, token, room, channel, turn_id):
        c = self.conversation
        snap = c.authority.snapshot(token, room, channel)
        with c.engine.connect() as conn:
            row = conn.execute(select(executions).where(*self.where(room, channel, turn_id))).mappings().first()
            turn = conn.execute(select(turns).where(*c.where(turns, room, channel), turns.c.id == turn_id)).mappings().first()
            if not turn or not c.authority.visible(snap, json.loads(turn['audience'])):
                raise OrgError('FORBIDDEN', 403)
        if not row: return None
        runner = self.runner(room, channel)
        task_response = runner.tasks.read(token, room, channel)
        task = task_response['task']
        with c.engine.connect() as conn:
            run = runner._public(runner._row(conn, room, channel, row['task_revision'])) if row['task_revision'] else None
        if run and (run['revision'] != row['task_revision'] or run['plan_version'] != row['plan_version']):
            run = None
        if c.authority.snapshot(token, room, channel) != snap:
            raise OrgError('TASK_CHANGED', 409)
        state = row['state']
        if state in {'preparing', 'running', 'ready'} and c.clock() >= row['expires_at']:
            state = 'expired'
        matching = bool(task and task.get('work_plan', {}).get('version') == row['plan_version'])
        if matching and task['status'] == 'completed' and task.get('delivery') == self.receipt(turn_id, run):
            state = 'accepted'
        if room == channel and state not in {'delivered', 'accepted'}:
            try:
                control = self.control(token, room, channel)
                stopped = control['state'] != 'active' or c.open(turn).get('execution_control_revision') != control['revision']
                if stopped:
                    state = ('stopping' if state == 'running' and run and run['status'] == 'running'
                             else 'stopped' if (run and run['status'] in {'ready','completed'}) or state == 'stopped'
                             else 'stop_unknown')
            except OrgError:
                state = 'stop_unknown'
        return dict(turn_id=turn_id, state=state, run=run,
                    task_revision=task['revision'] if matching else '',
                    can_accept=bool(matching and state == 'delivered' and
                        ('approve' in task_response['allowed_actions'] or 'submit' in task_response['allowed_actions'] and task['reviewer'] == snap['actor'])),
                    can_continue=state == 'ready' and row['actor'] == snap['actor'] and row['binding'] == snap['fingerprint'])

    def stop(self, token, room, channel, turn_id):
        c=self.conversation
        with c.engine.begin() as conn:
            c.lock(conn,room,channel)
            snap=c.authority.snapshot(token,room,channel,write=True)
            row=conn.execute(select(executions).where(*self.where(room,channel,turn_id))).mappings().first()
            if not row or not snap['manager'] or row['actor']!=snap['actor'] or row['binding']!=snap['fingerprint']:
                raise OrgError('FORBIDDEN',403)
            if row['state'] in {'stopping','stopped','stop_unknown'}:return
            if row['state'] not in {'ready','running','preparing','uncertain'}:raise OrgError('TASK_CHANGED',409)
            conn.execute(update(executions).where(*self.where(room,channel,turn_id))
                         .values(state='stop_unknown' if row['state']=='uncertain' else 'stopping' if row['state'] in {'running','preparing'} else 'stopped'))

    def advance(self, token, room, channel, turn_id, *, authorization_turn=None):
        if authorization_turn is not None and (type(authorization_turn) is not str or not re.fullmatch('[a-f0-9]{32}',authorization_turn)):raise OrgError('INVALID_REQUEST')
        c = self.conversation
        runner = self.runner(room, channel)
        with c.engine.begin() as conn:
            current=c.lock(conn, room, channel)
            if authorization_turn is not None:
                permission=conn.execute(select(turns).where(*c.where(turns,room,channel),turns.c.id==authorization_turn)).mappings().first()
                if not permission or permission['status']!='succeeded' or permission['sequence']!=current['sequence']:raise OrgError('TASK_CHANGED',409)
                saved_permission=c.open(permission)
                caller=c.authority.snapshot(token,room,channel,write=True)
                if (permission['actor']!=caller['actor'] or permission['binding']!=caller['fingerprint']
                        or saved_permission.get('task_intent') not in {'confirm','continue'} or saved_permission.get('semantic_target')!=turn_id):raise OrgError('FORBIDDEN',403)
            row = conn.execute(select(executions).where(*self.where(room, channel, turn_id))).mappings().first()
            if not row or row['state'] != 'ready' or c.clock() >= row['expires_at']:
                raise OrgError('TASK_PLAN_STATE', 409)
            self.require_control(conn, token, room, channel, turn_id)
            snap, _ = self.plan(conn, token, room, channel, turn_id, row['plan_digest'])
            if snap['fingerprint'] != row['binding'] or snap['actor'] != row['actor']:
                raise OrgError('FORBIDDEN', 403)
            conn.execute(update(executions).where(*self.where(room, channel, turn_id)).values(state='running'))
        try:
            run = runner.read(token, room, channel)['run']
            if not run or run['revision'] != row['task_revision'] or run['plan_version'] != row['plan_version']:
                raise OrgError('TASK_CHANGED', 409)
            def authorized(conn):
                live, _ = self.plan(conn, token, room, channel, turn_id, row['plan_digest'])
                if live['fingerprint'] != row['binding'] or c.clock() >= row['expires_at']:
                    raise OrgError('TASK_CHANGED', 409)
                turn = conn.execute(select(turns).where(*c.where(turns, room, channel), turns.c.id == turn_id)).mappings().one()
                source = c.open(turn).get('source')
                digest_value, context = c.context.effective(conn, room, channel, live)
                references = [dict(id='project-context', task_revision=digest_value, sha256=digest_value, content=c.context.prompt(context))] if any(context.values()) else []
                return references + (source['artifacts'] if source else [])
            def dispatch_guard():
                with c.engine.connect() as conn:
                    self.require_control(conn, token, room, channel, turn_id)
            response = runner.change(token, room, channel, row['task_revision'], run['version'], 'advance', authorization=authorized, dispatch_guard=dispatch_guard)
            try:
                dispatch_guard()
                stopped = False
            except OrgError as error:
                stopped = error.code
            if not stopped and response['run']['status'] == 'completed':
                runner.tasks.change(token, room, channel, 'submit', row['task_revision'],
                    str(uuid.uuid5(uuid.NAMESPACE_URL, f'channel-ai-submit:{turn_id}')),
                    dict(note=self.receipt(turn_id, response['run'])))
            state = ('stop_unknown' if stopped == 'TASK_CONTROL_UNAVAILABLE' else 'stopped') if stopped else 'delivered' if response['run']['status'] == 'completed' else 'ready' if response['run']['status'] == 'ready' else 'uncertain'
        except Exception:
            with c.engine.begin() as conn:
                conn.execute(update(executions).where(*self.where(room, channel, turn_id), executions.c.state.notin_(['stopping','stopped','stop_unknown'])).values(state='uncertain'))
            raise
        with c.engine.begin() as conn:
            c.lock(conn, room, channel)
            live = c.authority.snapshot(token, room, channel, write=True)
            if live['fingerprint'] != row['binding']:
                state = 'uncertain'
            current=conn.execute(select(executions).where(*self.where(room,channel,turn_id))).mappings().one()
            if current['state'] in {'stopping','stopped','stop_unknown'}:
                state='stop_unknown' if state=='uncertain' else 'stopped'
            conn.execute(update(executions).where(*self.where(room, channel, turn_id)).values(state=state))
        return self.read(token, room, channel, turn_id)

    @staticmethod
    def receipt(turn_id, run):
        return f"Channel AI delivery {turn_id}:{run['revision']}:{run['version']}" if run else ''

    def context(self, conn, token, room, channel, snapshot):
        """Only share a persisted delivery with its original, still-bound audience."""
        c, runner = self.conversation, self.runner(room, channel)
        task = runner.tasks._row(conn, room, channel)
        if not task or task['status'] not in {'in_progress', 'in_review', 'completed'}:
            return None
        definition = json.loads(task['definition'])
        for turn in reversed(c.rows(conn, room, channel)):
            row = conn.execute(select(executions).where(*self.where(room, channel, turn['id']))).mappings().first()
            if not row:continue
            usable = row['state'] in {'delivered', 'accepted', 'stopped'}
            if not usable and room == channel and row['state'] in {'ready', 'uncertain', 'stop_unknown'}:
                control = self.control(token, room, channel)
                usable = control['state'] != 'active' or c.open(turn).get('execution_control_revision') != control['revision']
            if not usable:continue
            if definition.get('work_plan', {}).get('version') != row['plan_version']:
                return None
            if not c.context.matches(c.open(turn).get('context_digest'), c.context.effective(conn, room, channel, snapshot)):
                return None
            audience = json.loads(turn['audience'])
            if any(audience.get(a) != b for a, b in c.authority.audience(snapshot).items()):
                return None
            run = runner._public(runner._row(conn, room, channel, row['task_revision']))
            if not run or run['status'] not in {'ready', 'completed'}:
                return None
            artifacts = [dict(id=s['artifact']['id'], task_revision=run['revision'],
                sha256=s['artifact']['sha256'], content=s['artifact']['content']) for s in run['steps'] if s.get('artifact')]
            if len(json.dumps(artifacts, ensure_ascii=False).encode()) > 20000:
                raise OrgError('TASK_RUN_CONTEXT_LIMIT', 409)
            return dict(turn_id=turn['id'], task_revision=task['revision'], artifacts=artifacts)
        return None

    def accept(self, token, room, channel, turn_id, revision):
        if type(revision) is not str or not re.fullmatch('[a-f0-9]{32}', revision):
            raise OrgError('INVALID_REQUEST')
        self.conversation.authority.snapshot(token, room, channel, write=True)
        with self.conversation.engine.connect() as conn:
            proposals = [r for r in self.conversation.rows(conn, room, channel)
                if r['status'] == 'succeeded' and self.conversation.open(r).get('result', {}).get('plan')]
            if not proposals or proposals[-1]['id'] != turn_id:
                raise OrgError('TASK_CHANGED', 409)
        delivery = self.read(token, room, channel, turn_id)
        if delivery and delivery['state'] == 'accepted':
            return delivery
        if not delivery or delivery['state'] != 'delivered' or delivery['task_revision'] != revision:
            raise OrgError('TASK_CHANGED', 409)
        runner = self.runner(room, channel)
        task = runner.tasks.read(token, room, channel)['task']
        if not delivery['can_accept'] or not delivery['run'] or delivery['run']['status'] != 'completed':
            raise OrgError('FORBIDDEN', 403)
        # Compatibility for deliveries produced before automatic submission.
        note = self.receipt(turn_id, delivery['run'])
        if task['status'] == 'in_progress':
            task = runner.tasks.change(token, room, channel, 'submit', revision,
                str(uuid.uuid5(uuid.NAMESPACE_URL, f'channel-ai-submit:{turn_id}')), dict(note=note))['task']
            revision = task['revision']
        if task.get('delivery') != note:
            raise OrgError('TASK_CHANGED', 409)
        runner.tasks.change(token, room, channel, 'approve', revision,
            str(uuid.uuid5(uuid.NAMESPACE_URL, f'channel-ai-approve:{turn_id}:{revision}')),
            dict(note='Accepted explicitly in channel AI conversation'))
        return self.read(token, room, channel, turn_id)
