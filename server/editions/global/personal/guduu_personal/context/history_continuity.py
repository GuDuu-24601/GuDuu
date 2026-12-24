# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Thread-scoped continuity across verified additive memory writes only.

Memory revocations, replacements, external edits and rule changes create no bridge.
No historical document or revision is rewritten. Old snapshots remain auditable.
"""


def stamp(account, natural=False):
    return [account.get('memory_revision', 0),
            account.get('natural_memory', {}).get('epoch') if natural else None]


def additive(before, after, natural=False):
    if before.get('rules_revision', 0) != after.get('rules_revision', 0):
        return False
    if before.get('memory_suppressed', []) != after.get('memory_suppressed', []):
        return False
    if natural:
        old = before.get('natural_memory', {})
        new = after.get('natural_memory', {})
        if old.get('blocked', []) != new.get('blocked', []):
            return False
        previous, current = old.get('facts', []), new.get('facts', [])
    else:
        previous, current = before.get('memories', []), after.get('memories', [])
    live = {v['id']: v for v in current}
    return len(current) > len(previous) and all(live.get(v['id']) == v for v in previous)


def record(account, before, thread, turn, natural=False):
    if not additive(before, account, natural):
        return False
    edge = {'thread': thread, 'turn': turn, 'natural': natural,
            'before': stamp(before, natural), 'after': stamp(account, natural)}
    account['memory_continuity'] = (account.get('memory_continuity', []) + [edge])[-40:]
    return True


def recallable(turn):
    # A correction or forget command can quote the withdrawn content verbatim.
    if turn.get('memory_restriction'):
        return False
    if turn.get('memory_command'):
        command, separator, _ = turn.get('text', '').replace('：', ':', 1).partition(':')
        return bool(separator and command.strip().casefold() in ('remember', '\u8bb0住', '記住'))
    return True


def compatible(turn, account, thread, natural=False):
    if not natural and turn.get('natural_epoch') is not None:
        return False
    current = [turn.get('memory_revision', 0), turn.get('natural_epoch')]
    target = stamp(account, natural)
    if current == target:
        return True
    for edge in account.get('memory_continuity', []):
        if edge['thread'] == thread and edge['natural'] == natural and edge['before'] == current:
            current = edge['after']
    return current == target
