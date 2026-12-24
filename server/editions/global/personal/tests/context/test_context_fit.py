# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
import json
import unittest
import uuid

from guduu_personal.catalog import native_capabilities as n
from guduu_personal.context import context_budget
from guduu_personal.context import conversation_associations
from guduu_personal.execution import execution_trace
from guduu_personal.goals import goal_followup


def goal(i, size=400):
    return {'id': 'g%03d' % i, 'revision': 1, 'title': 'Goal %d' % i, 'status': 'active', 'followup_enabled': True,
            'next_step': 'step', 'blocker': None, 'last_daily_review': None, 'steps': ['detail ' * (size // 7)],
            'completion_criteria': 'criteria ' * 20}


def candidate(i):
    return {'id': 'goal:c%02d' % i, 'kind': 'goal', 'title': 'Candidate %d' % i, 'turn': 't', 'updated': i,
            'version': 1, 'revision': 'r', 'relation': 'unlinked',
            'original': {'thread': 'x', 'turn': 't', 'created': 1, 'text': '原文' * 600}}


class _Rows:
    def fetchone(self):
        return None  # No retained source turn: the trace records nothing.


class _Database:
    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def execute(self, *args):
        return _Rows()


class _Host:
    def database(self):
        return _Database()


class TurnScope(unittest.TestCase):
    def turn(self, name=None):
        token = execution_trace.begin(_Host(), 'owner', name or uuid.uuid4().hex)
        self.addCleanup(execution_trace.end, token)


class Ledger(TurnScope):
    def test_room_counts_only_this_turns_earlier_components(self):
        self.assertEqual(context_budget.room(('native',)), context_budget.SYSTEM - context_budget.LATER_SYSTEM_RESERVE)
        self.turn('a')
        context_budget.component('native', 'x' * 20000)
        context_budget.component('capabilities', 'y' * 10000)
        self.assertEqual(context_budget.room(('native', 'capabilities')),
                         context_budget.SYSTEM - context_budget.LATER_SYSTEM_RESERVE - 30000)
        context_budget.component('native', 'x' * 5000)  # A later model call in the turn replaces, not adds.
        self.assertEqual(context_budget.room(('native',)), context_budget.SYSTEM - context_budget.LATER_SYSTEM_RESERVE - 5000)
        self.turn('b')
        self.assertEqual(context_budget.room(('native', 'capabilities')),
                         context_budget.SYSTEM - context_budget.LATER_SYSTEM_RESERVE)


class GoalIndex(TurnScope):
    def test_small_index_is_unchanged(self):
        self.turn()
        goals = [goal(i) for i in range(3)]
        text = goal_followup.prompt(goals, None)
        self.assertIn(json.dumps(goals, ensure_ascii=False), text)
        self.assertNotIn('left out of this index', text)

    def test_large_index_fits_and_keeps_the_decided_goal(self):
        self.turn()
        context_budget.component('native', 'x' * 23740)
        context_budget.component('capabilities', 'y' * 20803)
        goals = [goal(i, 900) for i in range(60)]
        decision = {'action': 'update', 'id': 'g045'}
        text = goal_followup.prompt(goals, decision)
        self.assertLess(len(text), 4500)
        self.assertIn('further existing goals were left out', text)
        start = text.index('Current goal index: ') + len('Current goal index: ')
        index, _ = json.JSONDecoder().raw_decode(text[start:])
        self.assertEqual(index[0]['id'], 'g045')
        self.assertLess(len(index), 60)


class Associations(TurnScope):
    def test_candidates_fit_shortened_and_ranked(self):
        self.turn()
        context_budget.component('native', 'x' * 18000)
        context_budget.component('capabilities', 'y' * 20803)
        context_budget.component('goals', 'z' * 3000)
        candidates = [candidate(i) for i in range(12)]
        text = conversation_associations.prompt(candidates)
        self.assertTrue(text)
        self.assertLess(len(text), context_budget.room(('native', 'capabilities', 'goals')))
        self.assertIn('goal:c00', text)
        self.assertIn('[excerpt; original text continues]', text)
        self.assertEqual(candidates[0]['original']['text'], '原文' * 600)  # The live candidate is not modified.

    def test_no_room_drops_the_section(self):
        self.turn()
        context_budget.component('native', 'x' * 48000)
        self.assertEqual(conversation_associations.prompt([candidate(0)]), '')


class ProductionShape(TurnScope):
    def test_previously_rejected_turn_now_fits_the_system_envelope(self):
        # Component sizes of a production turn rejected at 101,213 system characters.
        self.turn()
        native = context_budget.component('native', 'n' * 23740)
        capabilities = context_budget.component('capabilities', 'c' * 20803)
        goals = context_budget.component('goals', goal_followup.prompt([goal(i, 900) for i in range(40)], None))
        associations = context_budget.component('associations', conversation_associations.prompt([candidate(i) for i in range(12)]))
        system = native + capabilities + goals + associations + 'r' * 1279 + 'b' * 4500
        self.assertLess(len(system), context_budget.SYSTEM - 8000)
        context_budget.check([{'role': 'system', 'content': system}, {'role': 'user', 'content': 'hi'}])


class CompactNativeReport(unittest.TestCase):
    def surface(self):
        return dict(version=2, platform='mac_catalyst', context='12345678-1234-1234-1234-123456789012',
                    settings={k: v[0] for k, v in n.V2_SETTINGS.items()},
                    features=[dict(id=k, availability=v, ai_access='unavailable' if v == 'unavailable' else 'open_on_device',
                                   service_state='not_implemented' if v == 'planned' else 'unknown')
                              for k, v in n.V2_FEATURES.items()],
                    actions=list(n.V2_ACTIONS), last_receipt=None)

    def test_every_feature_is_grouped_once_with_its_state(self):
        value = n.clean(self.surface())
        value['features'][0] = {**value['features'][0], 'service_state': 'ready'}
        report = n.compact_report(value)
        ids = [i for group in report['features_by_access'].values() for i in group]
        self.assertEqual(sorted(ids), sorted(n.V2_FEATURES))
        for item in value['features']:
            self.assertIn(item['id'], report['features_by_access'][item['availability'] + '/' + item['ai_access']])
        self.assertEqual(report['service_states'], {value['features'][0]['id']: 'ready'})
        self.assertNotIn('features', report)

    def test_prompt_uses_the_compact_report_and_explains_it(self):
        text = n.prompt(n.clean(self.surface()))
        self.assertIn('features_by_access', text)
        self.assertIn('service_states lists it', text)
        self.assertNotIn('"service_state": "unknown"', text)


if __name__ == '__main__':
    unittest.main()


class LastResortReduction(TurnScope):
    """Production 2026-12-11: native 20.6k + capabilities 29.7k + tools 8.9k exceeded 64,000."""

    def test_assemble_replaces_optional_components_instead_of_failing(self):
        self.turn()
        native = context_budget.component('native', context_budget.fallback('N' * 20600, 'n' * 9000))
        capabilities = context_budget.component('capabilities', 'C' * 29700)
        goals = context_budget.component('goals', context_budget.fallback('G' * 1400, 'g' * 300))
        system = native + capabilities + goals + 'T' * 8900 + 'B' * 8000
        self.assertGreater(len(system), context_budget.SYSTEM)
        rows = context_budget.assemble(system, [], '我需要你給我調整下界面顏色')
        kept = rows[0]['content']
        self.assertLessEqual(len(kept), context_budget.SYSTEM)
        self.assertIn('C' * 29700, kept)            # Mandatory components are untouched.
        self.assertIn('g' * 300, kept)              # Cheapest loss first: goals before native.
        self.assertIn('n' * 9000, kept)

    def test_stops_as_soon_as_the_system_fits(self):
        self.turn()
        native = context_budget.component('native', context_budget.fallback('N' * 20000, 'n' * 5000))
        goals = context_budget.component('goals', context_budget.fallback('G' * 6000, 'g' * 100))
        system = native + goals + 'C' * 40000
        kept = context_budget.assemble(system, [], 'q')[0]['content']
        self.assertIn('N' * 20000, kept)
        self.assertIn('g' * 100, kept)

    def test_fitting_system_is_unchanged_and_other_turns_do_not_leak(self):
        self.turn('first')
        context_budget.component('native', context_budget.fallback('N' * 30000, 'n'))
        self.turn('second')
        system = 'N' * 30000 + 'C' * 40000
        with self.assertRaises(context_budget.ContextLimit):
            context_budget.assemble(system, [], 'q')
        self.turn('third')
        small = context_budget.component('native', context_budget.fallback('N' * 100, 'n'))
        self.assertEqual(context_budget.assemble(small, [], 'q')[0]['content'], small)

    def test_native_prompt_keeps_the_app_skill_and_selected_protocols(self):
        from guduu_personal.catalog import app_skill
        from test_native_capabilities import surface
        self.turn()
        value = surface()
        value.update(version=3, actions=list(n.V3_ACTIONS + n.IDEA_ACTIONS + n.WRITE_ACTIONS + n.PUBLISH_ACTIONS),
                     permissions={k: 'unknown' for k in ('microphone', 'speech', 'notifications')})
        value = n.clean(value)
        self.assertTrue(app_skill.route('我需要你給我調整下界面顏色'))
        full = n.prompt(value)
        smaller = context_budget._turn_map(context_budget._fallbacks)[full]
        self.assertLess(len(smaller), len(full))
        self.assertIn(app_skill.prompt(value), smaller)
        self.assertIn('Native report:', smaller)
        self.assertNotIn(n.connector_write_prompt(value), smaller)
        self.assertIn(n.connector_write_prompt(value), full)


class CatalogReduction(TurnScope):
    """Production 2026-12-16: a Gmail question had native 21.5k, capabilities 34.0k, tools 11.7k
    and goals 3.8k; after native and goals were reduced the system was still 75.5k of 64k."""

    def catalog(self, selected=()):
        from guduu_personal.catalog import capability_catalog
        value = capability_catalog.project({'enabled': True, 'source': 'platform'}, None, None)
        return capability_catalog, capability_catalog.prompt(value, compact=True, selected=set(selected))

    def test_catalog_is_reduced_last_and_keeps_every_row(self):
        self.turn()
        module, full = self.catalog({'gmail.read'})
        smaller = context_budget._turn_map(context_budget._fallbacks)[full]
        self.assertLess(len(smaller), len(full))
        self.assertIn(full.split('\nCatalog: ', 1)[1], smaller)      # Every catalog row stays.
        self.assertIn(module.GUIDE_CATALOG, smaller)
        self.assertIn(module.REDUCED_NOTE, smaller)
        self.assertLessEqual(len(smaller) - len(full.split('\nCatalog: ', 1)[1]), module.REDUCED_GUIDE_LIMIT + 200)
        native = context_budget.component('native', context_budget.fallback('N' * 21544, 'n' * 17734))
        capabilities = context_budget.component('capabilities', full)
        goals = context_budget.component('goals', context_budget.fallback('G' * 3794, 'g' * 2518))
        system = native + capabilities + goals + 'T' * 11724 + 'B' * 3200
        self.assertGreater(len(system), context_budget.SYSTEM)
        kept = context_budget.assemble(system, [], '你看下我的郵箱有什麼郵件')[0]['content']
        self.assertLessEqual(len(kept), context_budget.SYSTEM)
        self.assertIn(smaller, kept)
        self.assertIn('n' * 17734, kept)                              # Native is reduced before the catalog.

    def test_catalog_stays_whole_when_the_system_fits(self):
        self.turn()
        _, full = self.catalog()
        system = context_budget.component('capabilities', full) + 'T' * 11724
        self.assertEqual(context_budget.assemble(system, [], 'q')[0]['content'], system)

    def test_full_catalog_has_no_fallback(self):
        self.turn()
        from guduu_personal.catalog import capability_catalog
        value = capability_catalog.project({'enabled': True, 'source': 'platform'}, None, None)
        full = capability_catalog.prompt(value)
        self.assertNotIn(full, context_budget._turn_map(context_budget._fallbacks))
