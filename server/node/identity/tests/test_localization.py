# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
import pytest
from helpers import Harness
from guduu_node_identity.localization import MESSAGES


@pytest.mark.parametrize('header,expected,title', [('zh-CN','zh-TW','建立你的 GuDuu OS 帳號'),('zh-Hant-HK','zh-TW','建立你的 GuDuu OS 帳號'),('ja-JP','ja','GuDuu OS アカウントを作成'),('ko-KR','ko','GuDuu OS 계정 만들기'),('de-DE','en','Create your GuDuu OS account')])
def test_supported_browser_languages(header, expected, title):
    h = Harness()
    response = h.get('/signup', headers={'Accept-Language':header})
    html = response.get_data(as_text=True)
    assert response.headers['Content-Language'] == expected
    assert title in html
    assert 'value="zh-CN"' not in html
    assert '創建' not in html


def test_language_switch_preserves_pending_verification_and_rejects_redirects():
    h = Harness()
    csrf = h.csrf('/signup')
    h.post('/login',data={'csrf':csrf,'email':'test@example.com'})
    assert h.post('/language',data={'language':'ja'}).status_code == 400
    assert h.post('/language',data={'csrf':csrf,'language':'zh-CN'}).status_code == 400
    response = h.post('/language',data={'csrf':csrf,'language':'ja','return_path':'https://evil.example'})
    assert response.headers['Location'] == '/login'
    html = h.get('/login/verify').get_data(as_text=True)
    assert 'メール認証コードを入力' in html
    assert len(h.mailbox.sent) == 1
    # Switching language does not invalidate the code or sign-in transaction.
    assert h.post('/login/verify',data={'csrf':csrf,'code':h.mailbox.last_code('test@example.com')}).status_code == 302
    assert h.get('/').headers['Content-Language'] == 'ja'


def test_catalogs_have_complete_keys_and_matching_interpolation():
    import re
    for catalog in MESSAGES.values():
        assert catalog.keys() == MESSAGES['en'].keys()
        for key, value in catalog.items():
            # Translations may reorder named placeholders while preserving multiplicity.
            assert sorted(re.findall(r'\{\w+\}',value)) == sorted(re.findall(r'\{\w+\}',MESSAGES['en'][key]))


def test_template_literal_keys_exist_in_source_and_generated_catalogs():
    import json
    import re
    from pathlib import Path
    root = Path(__file__).resolve().parents[3]
    source = json.loads((root / 'assets/identity-auth/messages.json').read_text())
    assert source == MESSAGES
    for template in (root / 'node/identity/guduu_node_identity/templates').glob('*.html'):
        for key in re.findall(r"\bt\(['\"]([^'\"]+)['\"]\s*\)", template.read_text()):
            for language, catalog in source.items():
                assert key in catalog, (template.name, language, key)
