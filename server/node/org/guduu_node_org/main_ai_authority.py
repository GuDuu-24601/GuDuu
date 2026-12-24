# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Main AI capability catalog, privilege rings and escalation policy.

Pure policy: no I/O. One Main AI works in two rings:
- ``system``: the outside-channel Main AI control plane, gated by tiers L0..L3.
- ``channel``: the same Main AI scoped to a channel's granted capabilities;
  anything outside the ring escalates to Main AI or to explicit human consent.
L3 work (missing capabilities, self-evolution) always needs a human decision
and an isolated worktree; no setting can weaken that.
"""
import hashlib
import json
import re

RINGS = ('system', 'channel')
TIERS = ('L0', 'L1', 'L2', 'L3')
REQUEST_KINDS = ('permission', 'broker', 'develop')
SCOPES = ('once', 'channel', 'system')
TERMINAL_SLOTS = ('main-ai', 'primary')


def _capability(name, domain, tier, description, supports, scopes=('once', 'channel'), isolated=False):
    return name, dict(name=name, domain=domain, tier=tier, description=description,
                      supports=supports, grantable_scopes=scopes, isolated_worktree=isolated)


CAPABILITIES = dict([
    _capability('channel.manage', 'channels', 'L2',
                'Manage channel settings, topic, rename, or membership across channels.', ('permission', 'broker')),
    _capability('channel.cross_read', 'channels', 'L1',
                'Read authorized context or artifacts from another channel via Main AI brokering.', ('permission', 'broker')),
    _capability('channel.cross_dispatch', 'channels', 'L2',
                'Coordinate or dispatch tasks into another channel.', ('permission', 'broker')),
    _capability('connector.github', 'connectors', 'L2',
                'Access, broker, or bind GitHub repositories, issues, PRs, or CI checks.', ('permission', 'broker', 'develop')),
    _capability('connector.mcp', 'connectors', 'L2',
                'Use or delegate a managed MCP provider tool for a channel.', ('permission', 'broker', 'develop')),
    _capability('connector.email', 'connectors', 'L2',
                'Monitor an authorized email inbox, summarize urgent mail, and draft or send replies with human consent.',
                ('permission', 'broker', 'develop')),
    _capability('supervisor.watch', 'supervisor', 'L1',
                'Periodically watch channel tasks, escalations, and bound feeds to proactively brief the user.',
                ('permission', 'broker')),
    _capability('workspace.coding', 'coding', 'L2',
                'Bind or execute commands inside an isolated project coding workspace.', ('permission', 'broker', 'develop')),
    _capability('terminal.project_dev', 'terminal', 'L2',
                'Dispatch a structured coding or debugging task to the desktop AI terminal.', ('permission', 'develop')),
    _capability('terminal.self_evolve', 'system', 'L3',
                'Develop a missing GuDuu capability in an isolated git worktree via the desktop terminal for human review.',
                ('develop',), ('once', 'system'), True),
    _capability('system.capability_gap', 'system', 'L3',
                'Escalate a missing system capability not yet implemented so Main AI can plan and develop it via terminal.',
                ('develop',), ('once', 'system'), True),
])

_CAPABILITY_PATTERN = re.compile(r'[a-z][a-z0-9_.-]{1,63}')


def catalog():
    return [dict(item, supports=list(item['supports']), grantable_scopes=list(item['grantable_scopes']),
                 isolated_worktree=bool(item['isolated_worktree'])) for item in CAPABILITIES.values()]


def capability_spec(name):
    if not isinstance(name, str) or name not in CAPABILITIES:
        raise ValueError('unknown_capability')
    return CAPABILITIES[name]


def evaluate(ring, capability, *, granted=(), request_kind='permission', personal=True):
    """Return whether ``ring`` may exercise ``capability`` now or must escalate."""
    if ring not in RINGS:
        raise ValueError('invalid_ring')
    if request_kind not in REQUEST_KINDS:
        raise ValueError('invalid_request_kind')
    spec = capability_spec(capability)
    tier = spec['tier']

    def outcome(allowed, requires, state, path, isolated=False):
        return dict(ring=ring, capability=capability, tier=tier, allowed=allowed, requires=requires,
                    initial_state=state, recommended_path=path, isolated_worktree=isolated)

    if request_kind == 'develop' or tier == 'L3':
        return outcome(False, 'human', 'pending_human', 'terminal_dev', bool(spec['isolated_worktree']) or tier == 'L3')
    if ring == 'system':
        if tier in ('L0', 'L1'):
            return outcome(True, 'none', 'approved_once', 'execute')
        return outcome(False, 'human', 'pending_human', 'grant')
    if capability in set(granted):
        return outcome(True, 'none', 'approved_channel', 'execute')
    if request_kind == 'broker' and personal:
        return outcome(False, 'main_ai', 'pending_main_ai', 'broker')
    return outcome(False, 'human', 'pending_human', 'grant')


def validate_escalation_input(*, capability, request_kind, scope, reason, proposed_action=''):
    if not isinstance(capability, str) or not _CAPABILITY_PATTERN.fullmatch(capability) or capability not in CAPABILITIES:
        raise ValueError('unknown_capability')
    spec = CAPABILITIES[capability]
    if not isinstance(request_kind, str) or request_kind not in spec['supports']:
        raise ValueError('invalid_request_kind')
    if not isinstance(scope, str) or scope not in SCOPES:
        raise ValueError('invalid_scope')
    if scope != 'once' and scope not in spec['grantable_scopes']:
        raise ValueError('scope_not_grantable')
    if not isinstance(reason, str) or not reason.strip() or len(reason.strip()) > 1000 or '\x00' in reason:
        raise ValueError('invalid_reason')
    if not isinstance(proposed_action, str) or len(proposed_action) > 2000 or '\x00' in proposed_action:
        raise ValueError('invalid_proposed_action')
    return dict(capability=capability, request_kind=request_kind, scope=scope, reason=reason.strip(),
                proposed_action=proposed_action.strip(), tier=spec['tier'],
                isolated_worktree=bool(spec['isolated_worktree']) or spec['tier'] == 'L3')


def build_terminal_brief(*, escalation_id, room_id, capability, request_kind, reason, proposed_action,
                         isolated_worktree, note=''):
    """Bounded, human-reviewable development brief; storing it executes nothing."""
    lines = [f'[Main AI Escalation {escalation_id}]', f'Channel: {room_id}',
             f'Capability: {capability} ({request_kind})', f'Goal / Gap: {reason}']
    if proposed_action:
        lines.append(f'Proposed action: {proposed_action}')
    if note:
        lines.append(f'Human guidance: {note}')
    if isolated_worktree:
        lines.append('Safety rule (L3): Develop in an isolated git worktree/branch, run tests, '
                     'and return a reviewable diff/PR summary. Do not hot-mutate the running app in place.')
    else:
        lines.append('Safety rule (L2): Verify repository scope and tests, then return a concise receipt to the channel.')
    return '\n'.join(lines)[:3800]


def policy_version():
    return hashlib.sha256(json.dumps(catalog(), sort_keys=True, separators=(',', ':')).encode()).hexdigest()


POLICY_KEYS = ('auto_broker_l1', 'allow_channel_grants_l2', 'proactive_briefings')


def default_policy():
    return dict(auto_broker_l1=True, allow_channel_grants_l2=True, proactive_briefings=True,
                l3_isolated_worktree_required=True, l3_human_approval_required=True)


def normalize_policy(raw):
    base = default_policy()
    if not isinstance(raw, dict):
        return base
    for key in POLICY_KEYS:
        if key in raw:
            if type(raw[key]) is not bool:
                raise ValueError('invalid_policy')
            base[key] = raw[key]
    # L3 safety invariants cannot be weakened by user or model settings.
    base['l3_isolated_worktree_required'] = True
    base['l3_human_approval_required'] = True
    return base
