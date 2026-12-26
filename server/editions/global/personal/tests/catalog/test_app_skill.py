# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
import unittest
from unittest import mock

from guduu_personal.catalog import app_skill
from guduu_personal.catalog import launch_policy
from guduu_personal.catalog import native_capabilities as n
from guduu_personal.channel import main_chat_send
from guduu_personal.execution import execution_trace

ALL_ACTIONS = set(n.V3_ACTIONS + n.IDEA_ACTIONS + n.FEATURE_ACTIONS + n.MANAGE_ACTIONS + n.WRITE_ACTIONS
                  + n.PUBLISH_ACTIONS + n.WORKSPACE_ACTIONS + n.LOCAL_ACTIONS + n.MAC_ACTIONS + n.DOUYIN_ACTIONS + n.CHANNEL_ACTIONS
                  + n.EXTERNAL_ACTIONS)


def surface():
    return dict(version=2, platform='mac_catalyst', context='12345678-1234-1234-1234-123456789012',
                settings={k: v[0] for k, v in n.V2_SETTINGS.items()},
                features=[dict(id=k, availability=v, ai_access='open_on_device', service_state='unknown')
                          for k, v in n.V2_FEATURES.items()],
                actions=list(n.V2_ACTIONS), last_receipt=None)


class Registry(unittest.TestCase):
    def test_every_feature_setting_and_action_belongs_to_exactly_one_area(self):
        features = [f for part in app_skill.PARTITIONS.values() for f in part['features']]
        self.assertEqual(sorted(features), sorted(app_skill.availability()))
        self.assertEqual(len(features), len(set(features)))
        settings = [s for part in app_skill.PARTITIONS.values() for s in part['settings']]
        self.assertEqual(sorted(settings), sorted(n.ALL_SETTINGS))
        listed = {a for part in app_skill.PARTITIONS.values() for a in part['actions']}
        self.assertLessEqual(listed, ALL_ACTIONS)
        self.assertEqual(ALL_ACTIONS - listed, set(app_skill.MODEL_EXCLUDED_ACTIONS))

    def test_catalog_device_surfaces_are_all_described(self):
        from guduu_personal.catalog import capability_catalog
        items = capability_catalog.project({'enabled': True}, {'platform': 'mac_catalyst'})['items']
        devices = {i['id'][len('device.'):] for i in items if i['id'].startswith('device.')}
        self.assertLessEqual(devices, set(app_skill.availability()))

    def test_committed_skill_matches_registry(self):
        with launch_policy.using('development'):
            files = app_skill.render()
        for path, text in files.items():
            self.assertEqual((app_skill.SKILL / path).read_text(encoding='utf-8'), text, path)
        committed = {str(p.relative_to(app_skill.SKILL)) for p in app_skill.SKILL.rglob('*') if p.is_file()}
        self.assertEqual(committed, set(files))

    def test_appearance_guide_states_the_real_options(self):
        text = app_skill.reference('appearance-language')
        self.assertIn('`appearance`: light, dark', text)
        self.assertIn('`skin`: j, l, classic', text)
        self.assertIn('only when the report', text)

    def test_release_profile_hides_unreleased_features(self):
        with launch_policy.using('personal-v1'):
            text = app_skill.index()
            for name, part in app_skill.PARTITIONS.items():
                for feature in part['features']:
                    released = launch_policy.allowed('capabilities', 'device.' + feature)
                    line = next((l for l in text.splitlines() if l.startswith('- ' + name + ':')), '')
                    self.assertEqual(feature in line.split('(', 1)[-1], released, feature)


class Routing(unittest.TestCase):
    HITS = {
        '我需要你給我調整下界面顏色': 'appearance-language',
        '把界面改成深色': 'appearance-language',
        '請把語言切換成英文': 'appearance-language',
        'Switch to dark mode please': 'appearance-language',
        'テーマをダークモードに変更して': 'appearance-language',
        '다크 모드로 바꿔줘': 'appearance-language',
        '打開我的目標': 'ideas-goals',
        'Open my goals': 'ideas-goals',
        '幫我刪除這條記憶': 'ai-preferences',
        '修改我的暱稱': 'account',
        '打開終端': 'mac-terminal',
        '這個app能不能改一下': 'appearance-language',
    }
    MISSES = (
        '這首詩的顏色意象是什麼',
        'NASA 和 NOAA 的 2023 年全球溫度數據差異是什麼',
        '幫我寫一封感謝信',
        'What does the word settings mean?',
        '今天天氣怎麼樣',
        'Explain how photosynthesis works',
    )

    def test_app_requests_route_to_their_area(self):
        for text, area in self.HITS.items():
            self.assertIn(area, app_skill.partitions(text), text)

    def test_ordinary_questions_stay_on_the_plain_path(self):
        for text in self.MISSES:
            self.assertEqual(app_skill.partitions(text), (), text)
        self.assertEqual(app_skill.partitions(None), ())

    def test_selection_is_bound_to_the_routing_turn(self):
        token = execution_trace.begin(object(), 'owner', 'turn-1')
        try:
            self.assertTrue(app_skill.route('把界面改成深色'))
            self.assertEqual(app_skill.selected(), ('appearance-language',))
        finally:
            execution_trace.end(token)
        token = execution_trace.begin(object(), 'owner', 'turn-2')
        try:
            self.assertEqual(app_skill.selected(), ())
        finally:
            execution_trace.end(token)
        self.assertEqual(app_skill.selected(), ())

    def test_native_prompt_carries_index_and_selected_area(self):
        token = execution_trace.begin(object(), 'owner', 'turn-3')
        try:
            plain = n.prompt(surface())
            self.assertIn('GUDUU APP SKILL', plain)
            self.assertIn('- appearance-language:', plain)
            self.assertNotIn('Skins (colour sets', plain)
            app_skill.route('把界面改成深色')
            routed = n.prompt(surface())
            self.assertIn('Skins (colour sets', routed)
            self.assertIn('app.set_preference', routed)
        finally:
            execution_trace.end(token)
        legacy = dict(version=1, platform='ios', settings=dict(appearance='dark', language='en'),
                      features=[dict(id=k, availability=v[0], ai_access=v[1]) for k, v in n.FEATURES.items()])
        self.assertNotIn('GUDUU APP SKILL', n.prompt(legacy))

    def test_plain_send_defers_app_requests_before_any_model_call(self):
        def user(text):
            return [{'role': 'system', 'content': main_chat_send.PROMPT}, {'role': 'user', 'content': text}]

        with mock.patch.object(main_chat_send, 'approved_endpoint', side_effect=AssertionError('dispatched')) as gate:
            self.assertIsNone(main_chat_send.answer({}, user('我需要你給我調整下界面顏色'), 'owner', 't', None))
            gate.assert_not_called()
            with self.assertRaisesRegex(AssertionError, 'dispatched'):
                main_chat_send.answer({'endpoint': 'https://fixture.invalid'}, user('今天天氣怎麼樣'), 'owner', 't', None)
        media = [{'role': 'user', 'content': [{'type': 'text', 'text': '切換到深色模式'}, {'type': 'image_url'}]}]
        self.assertEqual(main_chat_send._request_text(media), '切換到深色模式')


if __name__ == '__main__':
    unittest.main()


class OwnerRetest20261211(unittest.TestCase):
    """The second identical request found the app already dark and asked instead of offering light."""

    def test_skill_states_the_app_can_be_operated(self):
        from guduu_personal.catalog import app_skill
        text = app_skill.index()
        self.assertIn('You can operate this app', text)
        self.assertIn('Never say you have no interface', text)

    def test_routed_appearance_request_toggles_to_the_other_theme(self):
        from guduu_personal.catalog import app_skill
        text = app_skill.reference('appearance-language')
        self.assertIn('switching to the other theme', text)
        self.assertIn('dark to light', text)
        self.assertIn('Do not refuse because the app is already in one theme', text)


class OwnerRetest20261211Second(unittest.TestCase):
    """After #269 the same conversation still refused: four earlier refusals and a no-op rule won."""

    def test_protocol_says_a_valueless_toggle_is_a_real_change(self):
        from guduu_personal.catalog import app_skill, native_capabilities as n
        surface = dict(version=2, platform='macos', settings=dict(appearance='dark', language='zh-Hant'),
                       features=[dict(id=k, availability=v[0], ai_access=v[1]) for k, v in n.FEATURES.items()])
        text = n.prompt(surface)
        self.assertIn('never a no-op: propose the card', text)
        self.assertNotIn('Do not emit no-op changes', text)
        self.assertIn('a request without a value means the other value', app_skill.reference('appearance-language'))

    def test_earlier_card_less_app_replies_are_omitted_for_an_app_request(self):
        from guduu_personal.catalog import app_skill
        from guduu_personal.context import history_compaction as h
        from guduu_personal.execution import execution_trace
        card = 'OK\n```guduu-action\n{"intent": "app.set_preference"}\n```'
        turns = [
            {'text': '我需要你給我調整下界面顏色', 'reply': card},
            {'text': '我需要你給我調整下界面顏色', 'reply': '我這邊沒有可以操作的界面'},
            {'text': '今天天氣怎麼樣', 'reply': '晴天'},
            {'text': '切換到深色模式', 'reply': 'done', 'native_action_receipt': {'intent': 'app.set_preference'}},
        ]
        # Not an app request: history is unchanged.
        self.assertEqual(h.compact_history(turns)[3]['content'], '我這邊沒有可以操作的界面')
        token = execution_trace.begin(None, 'owner', 'turn')
        try:
            app_skill.route('我需要你給我調整下界面顏色')
            contents = [m['content'] for m in h.compact_history(turns)]
        finally:
            execution_trace._scope.reset(token)
        self.assertIn(card, contents)
        self.assertNotIn('我這邊沒有可以操作的界面', contents)
        self.assertIn(h.OMITTED_APP_REPLY, contents)
        self.assertIn('晴天', contents)
        self.assertTrue(any(c.startswith('done') for c in contents))
        self.assertEqual(contents.count('我需要你給我調整下界面顏色'), 2)
