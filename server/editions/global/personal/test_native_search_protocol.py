# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Offline regression coverage for the production search wire contract."""
import unittest

import native_search


class NativeSearchProtocol(unittest.TestCase):
    def test_reviewed_models_remain_in_search_allowlist(self):
        self.assertTrue({
            'google/gemini-4-carbon', 'google/gemini-4-argon',
            'google/gemini-4-hydrogen',
        } <= native_search.GEMINI_MODELS)

    def test_inline_media_preserves_type_and_boundaries(self):
        for mime in ('image/jpeg', 'video/mp4', 'video/quicktime'):
            with self.subTest(mime=mime):
                messages = [
                    {'role': 'system', 'content': 'Synthetic fixture'},
                    {'role': 'user', 'content': [
                        {'type': 'text', 'text': 'Check this fixture'},
                        {'type': 'image_url', 'image_url': {
                            'url': f'data:{mime};base64,ZmFrZQ=='}},
                    ]},
                ]
                result = native_search.gemini_payload(messages, 1024)
                self.assertEqual(result['contents'][0]['parts'][1], {
                    'inlineData': {'mimeType': mime, 'data': 'ZmFrZQ=='}})
                self.assertEqual(result['tools'], [{'googleSearch': {}}])
                self.assertEqual(result['generationConfig']['maxOutputTokens'], 1024)
                for url in ('data:text/html;base64,ZmFrZQ==',
                            'https://example.invalid/video,ZmFrZQ=='):
                    messages[1]['content'][1]['image_url']['url'] = url
                    with self.assertRaises(ValueError):
                        native_search.gemini_payload(messages, 1024)


if __name__ == '__main__':
    unittest.main()
