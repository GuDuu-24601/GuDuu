# Copyright (c) 2026 GUDUUOS INC. SPDX-License-Identifier: AGPL-3.0-only
"""Apply GuDuu OS's auth shell to the pinned MAS templates, retaining all upstream forms."""
from pathlib import Path
import hashlib
import os

def patch_consent(html: str, identity_origin: str = 'https://id.staging.example.com') -> str:
    # The operator supplies this build setting; never derive it from a grant,
    # login hint, browser query or untrusted discovery response.
    from urllib.parse import urlsplit
    import re
    uri = urlsplit(identity_origin)
    try:
        port = uri.port
    except ValueError:
        raise ValueError('Identity origin must be an exact HTTPS hostname') from None
    # An IP-only self-hosted node serves identity on its own non-default port.
    exact = 'https://' + (uri.hostname or '') + (':' + str(port) if port not in (None, 443) else '')
    if identity_origin != '/guduu/identity' and (uri.scheme != 'https' or not uri.hostname or identity_origin != exact
            or uri.path or uri.query or uri.fragment
            or not re.fullmatch(r'[a-z0-9]+(?:[.-][a-z0-9]+)*', uri.hostname)):
        raise ValueError('Identity origin must be an exact HTTPS hostname')
    start = '{% block content %}'
    end = '{% endblock content %}'
    assert html.count(start) == html.count(end) == 1
    guard = """
  {% if (grant.raw_parameters.guduu_verified_return | default('')) == '1' and grant.login_hint and grant.login_hint != current_session.user.username %}
    <header class="page-heading"><h1 class="title">{{ _("guduu.select_verified_account") }}</h1></header>
    <p role="status">{{ _("guduu.select_verified_help") }}</p>
    <section data-guduu-account-selection>
      {{ logout.button(text=_("action.continue"), csrf_token=csrf_token, post_logout_action=action) }}
    </section>
  {% else %}
"""
    # An explicit request for yet another account must start fresh instead of
    # reusing the previously verified hint after an SSO-only logout.
    marker = '{% call logout.button(csrf_token=csrf_token, post_logout_action=action) %}'
    begin = html.index(marker)
    finish = html.index('{% endcall %}', begin) + len('{% endcall %}')
    old = html[begin:finish]
    other = """{% if (grant.raw_parameters.guduu_verified_return | default('')) == '1' %}
      <a class="cpd-button primary" data-kind="secondary" data-size="lg" href="__GUDUU_IDENTITY_ORIGIN__/login?fresh=1">{{ _("mas.consent.use_another_account") }}</a>
    {% else %}""" + old + '{% endif %}'
    other = other.replace('__GUDUU_IDENTITY_ORIGIN__', identity_origin)
    html = html[:begin] + other + html[finish:]
    return html.replace(start, start + guard).replace(end, '{% endif %}' + end)


p = Path('/templates/base.html')
s = p.read_text()
assert s.count('<body>') == 1 and s.count('</body>') == 1
digest = hashlib.sha256(Path("/build/auth.css").read_bytes()).hexdigest()[:16]
s = s.replace('</head>', f'    <link rel="stylesheet" href="/assets/guduu/auth.css?v={digest}">\n  </head>')
code = format(24601, '016b')
streams = ''.join('<div class="binary-column">' + ('<span>' + (('\n'.join(code) + '\n' * (3 + i % 5)) * 4) + '</span>') * 2 + '</div>' for i in range(52))
shell = '''<body class="binary-auth guduu-mas-auth">
<div class="header-footer-route-container">
<input class="binary-motion-toggle" type="checkbox" id="pause-background">
<label class="binary-motion-label" for="pause-background">{{ _("guduu.pause") }}</label>
<div class="binary-field" aria-hidden="true">''' + streams + '''</div>
<header class="guduu-mas-header"><a class="header-logo-link" href="/" aria-label="GuDuu OS"><img src="/assets/guduu/images/guduu-icon.svg" alt=""><span>GuDuu OS</span></a></header>
<main class="guduu-mas-layout"><section class="guduu-mas-intro"><h1>{{ _("guduu.welcome") }}<br>GuDuu OS</h1><p>{{ _("guduu.tagline") }}</p></section>'''
footer = """</main><footer class="guduu-language-footer"><label for="guduu-language">{{ _("guduu.language") }}</label>
<select id="guduu-language" name="language">
<option value="zh-TW" {% if lang == "zh-TW" %}selected{% endif %}>繁體中文（臺灣）</option>
<option value="ja" {% if lang == "ja" %}selected{% endif %}>日本語</option>
<option value="en" {% if lang == "en" %}selected{% endif %}>English</option>
<option value="ko" {% if lang == "ko" %}selected{% endif %}>한국어</option>
</select><span>© GUDUUOS INC.</span></footer></div>
<script src="/assets/guduu/language.js?v=4" defer></script></body>"""
s = s.replace('<body>', shell).replace('</body>', footer)
p.write_text(s)

# Keep upstream CSRF, consent and logout forms intact. Only replace presentation.
consent = Path('/templates/pages/consent.html')
content = consent.read_text()
old = '<div class="text-secondary cpd-text-body-md-regular">{{ matrix_user.mxid }}</div>'
assert content.count(old) == 1
content = content.replace(old, '<div class="text-secondary cpd-text-body-md-regular">{{ _("guduu.account") }}</div>')
consent.write_text(patch_consent(content, os.environ.get('GUDUU_IDENTITY_ORIGIN', 'https://id.staging.example.com')))
index = Path('/templates/pages/index.html')
content = index.read_text().replace('_("app.technical_description", discovery_url=discovery_url)', '_("guduu.tagline")')
index.write_text(content)

# Browser tabs are product UI too; cover both server-rendered and account pages.
for template in ('base.html', 'app.html'):
    page = Path('/templates') / template
    html = page.read_text()
    assert html.count('</head>') == 1
    html = html.replace('</head>', '<link rel="icon" type="image/svg+xml" href="/assets/guduu/images/guduu-icon.svg">\n</head>')
    page.write_text(html)

# Error pages can lack server locale context. Generate the presentation fallback
# from the same catalogs; it never reads credentials or chooses a redirect.
import json
catalogs = json.loads(Path('/build/overrides.json').read_text())
labels = {lang: catalogs[lang]['guduu'] for lang in ('zh-TW', 'en', 'ja', 'ko')}
Path('/build/recovery.bundle.js').write_text(
    'const GUDUU_ERROR_LOCALES = ' + json.dumps(labels, ensure_ascii=False) + ';\n' +
    Path('/build/recovery.js').read_text())

# Account SPA locale chunks differ from the server-rendered catalogs. Let its
# existing supported-language loader and English fallback resolve the locale;
# blindly preloading a missing chunk otherwise prevents the HTML from rendering.
app = Path('/templates/app.html')
html = app.read_text()
preload = "{{ include_asset('locales/' ~ lang ~ '.json') | indent(4) | safe }}"
assert html.count(preload) == 1
app.write_text(html.replace(preload, '{# Locale chunks are loaded by the account app with its supported-language fallback. #}'))
