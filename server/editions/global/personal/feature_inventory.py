# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Render the product skill's review copy from registered product capabilities."""
import argparse
from pathlib import Path

from guduu_personal.catalog import capability_catalog
from guduu_personal.catalog import feature_cards

REFERENCE = Path(__file__).parent / 'product_skills/guduu-feature-guide/references/features.md'


def render():
    from guduu_personal.catalog import launch_policy
    with launch_policy.using("personal-v1"):
        return _render()


def _render():
    # No owner, device session, provider requests or credentials are used as evidence.
    surface = {'platform': 'mac_catalyst', 'terminal_local': {'version': 1, 'status': 'idle'}, 'actions': ['app.open', 'app.local_file', 'app.mac_command', 'app.mac_screen', 'app.douyin'], 'douyin_local': {'version': 1, 'status': 'unknown'}}
    items = capability_catalog.project({'enabled': True}, surface)['items']
    groups = {'Core product operations': [], 'Device surfaces': [], 'Unavailable and planned': []}
    for item in sorted(items, key=lambda row: row['id']):
        identifier = item['id']
        if identifier.startswith('planned.') or item['execution'] == 'unavailable':
            group = 'Unavailable and planned'
        elif identifier.startswith('device.'):
            group = 'Device surfaces'
        else:
            group = 'Core product operations'
        groups[group].append(item)

    lines = ['# GuDuu feature inventory', '',
             'Generated from the server registry under personal-v1. Device surfaces include platform-specific entries. '
             'This is an implementation reference. Query the live catalog for account availability, authorization and health.']
    for group, rows in groups.items():
        lines.extend(['', '## ' + group, ''])
        for row in rows:
            lines.append(f"- `{row['id']}` — {row['purpose']}")
            if group == 'Core product operations' or row['actions']:
                lines.extend([f"  - Execution: {row['execution']}. Cost: {row['cost']}.",
                              f"  - Verification: {row['verification']}.",
                              f"  - Limits: {row['limits']}."])
            if row['actions']:
                lines.append('  - Actions: ' + ', '.join(sorted(row['actions'])))
    lines.extend(['', '## Confirmed settings and collection commands', ''])
    for op, fields in sorted(feature_cards.SCHEMAS.items()):
        from guduu_personal.catalog import launch_policy
        if launch_policy.allowed("feature_commands", op):
            lines.append(f"- `{op}` ({', '.join(sorted(fields))})")
    return '\n'.join(lines) + '\n'


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    content = render()
    if args.check:
        if REFERENCE.read_text(encoding='utf-8') != content:
            parser.exit(1, 'Regenerate with python3 feature_inventory.py\n')
    else:
        REFERENCE.write_text(content, encoding='utf-8')
