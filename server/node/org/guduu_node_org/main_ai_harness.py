# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Main AI one-step harness for actions proposed in conversation.

Read-only intents (scan watched channels, check mail, inspect GitHub) run on
the user's confirmation, or directly when the account's L1 policy allows it in
a personal scope. Writes need a confirmation bound to their exact content: a
first call returns the normalized parameters and a sealed, expiring
``confirmation``; only a confirmed call carrying that token for the same
account and content executes. A bare ``confirmed: true`` is refused with
``CONFIRMATION_REQUIRED`` so a card that never showed the content cannot write.
Sending mail is unavailable. Nothing is retried after an uncertain result.
"""
from . import main_ai_authority as authority_policy
from .main_ai_escalations import ControlBase, clean_text
from .main_ai_supervisor import MAX_INTERVAL, MIN_INTERVAL, SOURCE_TYPES
from .service import OrgError

HARNESS_ACTIONS = {
    'scan_channels': dict(capability='supervisor.watch', tier='L1', title='Scan watched channels', write=False),
    'check_email': dict(capability='connector.email', tier='L1', title='Check unread emails', write=False),
    'check_github': dict(capability='connector.github', tier='L1', title='Inspect GitHub repository issues & PRs',
                         write=False),
    'watch_channel': dict(capability='supervisor.watch', tier='L2', title='Update Main AI periodic channel watch',
                          write=True),
    'develop_in_terminal': dict(capability='system.capability_gap', tier='L3',
                                title='Dispatch feature development to Desktop AI Terminal (isolated worktree)',
                                write=True),
    'send_email_reply': dict(capability='connector.email', tier='L2', title='Send confirmed email reply',
                             write=True, unavailable=True),
}


class MainAIHarness(ControlBase):
    def _part(self, name, code):
        part = getattr(self.service, name, None)
        if part is None or not part.available():
            raise OrgError(code, 503)
        return part

    def _params(self, intent, params, room):
        """Validate and normalize exactly what will run; unknown keys are refused."""
        if params is None:
            params = {}
        if type(params) is not dict:
            raise OrgError('INVALID_REQUEST')
        allowed = dict(scan_channels=set(), check_email=set(), check_github={'repo'},
                       watch_channel={'source_type', 'enabled', 'interval_seconds', 'label'},
                       develop_in_terminal={'reason', 'proposed_action', 'terminal_slot'})[intent]
        if set(params) - allowed:
            raise OrgError('INVALID_REQUEST')
        if intent == 'check_github':
            return {'repo': clean_text(params['repo'], 201)} if params.get('repo') else {}
        if intent == 'watch_channel':
            normalized = dict(source_type=params.get('source_type', 'channel_state'),
                              enabled=params.get('enabled', True), interval_seconds=params.get('interval_seconds', 900),
                              label=clean_text(params.get('label'), 120))
            if (not room or normalized['source_type'] not in SOURCE_TYPES or type(normalized['enabled']) is not bool
                    or type(normalized['interval_seconds']) is not int
                    or not MIN_INTERVAL <= normalized['interval_seconds'] <= MAX_INTERVAL):
                raise OrgError('INVALID_REQUEST')
            return normalized
        if intent == 'develop_in_terminal':
            normalized = dict(reason=clean_text(params.get('reason'), 1000),
                              proposed_action=clean_text(params.get('proposed_action'), 2000),
                              terminal_slot=params.get('terminal_slot', 'main-ai'))
            if not room or not normalized['reason'] or normalized['terminal_slot'] not in authority_policy.TERMINAL_SLOTS:
                raise OrgError('INVALID_REQUEST')
            return normalized
        return {}

    def run(self, token, *, intent, confirmed=False, room_id=None, channel=None, params=None, confirmation=None):
        if intent not in HARNESS_ACTIONS:
            raise OrgError('INVALID_REQUEST')
        spec = HARNESS_ACTIONS[intent]
        if spec.get('unavailable'):
            raise OrgError('ACTION_UNAVAILABLE', 409)
        if type(confirmed) is not bool or (channel is not None and room_id is None):
            raise OrgError('INVALID_REQUEST')
        for value in (room_id, channel):
            if value is not None and (not isinstance(value, str) or not value.startswith('!') or len(value) > 255):
                raise OrgError('INVALID_REQUEST')
        ch = channel or room_id
        clean = self._params(intent, params, room_id)
        actor = self.actor(token)
        personal = True
        if room_id:
            snap = self.channel_snapshot(token, room_id, ch, write=spec['write'])
            personal = bool(snap.get('personal')) and len(snap.get('members') or {}) <= 1
        now = int(self.c.clock())
        card = dict(status='awaiting_confirmation', intent=intent, capability=spec['capability'], tier=spec['tier'],
                    title=spec['title'], isolated_worktree=spec['tier'] == 'L3', room_id=room_id, channel=ch,
                    params=clean)

        if spec['write']:
            content = dict(actor=actor, intent=intent, room_id=room_id, channel=ch, params=clean)
            if not confirmed:
                token, expires_at = self.confirmations.issue('harness', content, now)
                return dict(card, confirmation=token, expires_at=expires_at)
            self.confirmations.check('harness', confirmation, content, now)
        elif not confirmed:
            escalator = getattr(self.service, 'escalations', None)
            policy = authority_policy.default_policy()
            if escalator is not None and escalator.available():
                with self.engine.connect() as conn:
                    policy = escalator.read_policy(conn, actor)
            if not (policy['auto_broker_l1'] and personal):
                return card

        if intent == 'scan_channels':
            brief = self._part('supervisor', 'SUPERVISOR_UNAVAILABLE').scan_now(token)['briefing']
            summary = (f"Scanned {brief['watched_count']} watched channel(s): {brief['open_count']} open item(s), "
                       f"{brief['urgent_count']} urgent.")
            return dict(status='executed', intent=intent, tier=spec['tier'], summary=summary, briefing=brief)
        if intent == 'check_email':
            summary = self._part('connectors', 'CONNECTORS_UNAVAILABLE').email_check(token)['summary']
            return dict(status='executed', intent=intent, tier=spec['tier'], summary=summary)
        if intent == 'check_github':
            res = self._part('connectors', 'CONNECTORS_UNAVAILABLE').github_read(token, repo=clean.get('repo'))
            return dict(status='executed', intent=intent, tier=spec['tier'], summary=str(res['summary']))
        if intent == 'watch_channel':
            watch = self._part('supervisor', 'SUPERVISOR_UNAVAILABLE').upsert_watch(token, room_id, channel=ch, **clean)
            state = 'enabled' if watch['enabled'] else 'paused'
            return dict(status='executed', intent=intent, tier=spec['tier'], watch=watch,
                        summary=f"Periodic watch {state} for {watch['label'] or watch['channel']} ({watch['source_type']}).")
        escalator = self._part('escalations', 'AUTHORITY_UNAVAILABLE')
        # The confirmation token derives the id, so the same confirmation cannot create twice.
        created = escalator.create(token, room_id, channel=ch, capability='system.capability_gap',
                                   request_kind='develop', scope='system', reason=clean['reason'],
                                   proposed_action=clean['proposed_action'],
                                   escalation_id=self.confirmations.digest(confirmation)[:32])
        dispatched = escalator.resolve(token, room_id, created['id'], 'dispatch_terminal', channel=ch,
                                       terminal_slot=clean['terminal_slot'], note='Confirmed via Main AI harness.',
                                       expected_state={'pending_human'})
        return dict(status='dispatched_terminal', intent=intent, tier='L3', isolated_worktree=True,
                    escalation=dispatched, terminal_slot=dispatched['terminal_slot'],
                    terminal_brief=dispatched['terminal_brief'],
                    summary=f"Dispatched isolated-worktree development brief to Desktop AI Terminal "
                            f"({dispatched['terminal_slot']}).")
