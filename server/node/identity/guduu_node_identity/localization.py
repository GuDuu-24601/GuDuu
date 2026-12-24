# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""GuDuu UI locales. The catalog is generated from assets/identity-auth/messages.json."""
import json
from pathlib import Path

LANGUAGES = {'zh-TW': '繁體中文（臺灣）', 'ja': '日本語', 'en': 'English', 'ko': '한국어'}
MESSAGES = json.loads(Path(__file__).with_name('messages.json').read_text())


def normalize_locale(value):
    value = str(value or '').lower().replace('_', '-')
    if value.startswith('zh'):
        return 'zh-TW'
    for code in ('en', 'ja', 'ko'):
        if value == code or value.startswith(code + '-'):
            return code
    return None


def translate(locale, key, **values):
    return MESSAGES[locale].get(key, MESSAGES['en'].get(key, MESSAGES[locale]['無法繼續'])).format(**values)
