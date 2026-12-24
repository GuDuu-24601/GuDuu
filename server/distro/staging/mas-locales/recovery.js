// Copyright (c) 2026 GUDUUOS INC. SPDX-License-Identifier: AGPL-3.0-only
// Error responses lack MAS locale context. Only this error page uses a local
// presentation fallback; no cookies, authentication state or redirects are read.
(() => {
    const root = document.getElementById('guduu-login-error');
    if (!root) return;
    const normalize = value => {
        if (typeof value !== 'string') return undefined;
        if (/^zh(?:-|$)/i.test(value)) return 'zh-TW';
        const base = value.split('-')[0].toLowerCase();
        return ['en', 'ja', 'ko'].includes(base) ? base : undefined;
    };
    const requested = normalize(new URL(location.href).searchParams.get('ui_locales'));
    const lang = requested || (navigator.languages || []).map(normalize).find(Boolean) || 'en';
    const strings = GUDUU_ERROR_LOCALES[lang];
    document.documentElement.lang = lang;
    document.getElementById('login-error-title').textContent = strings.login_error_title;
    document.getElementById('login-error-help').textContent = strings.login_error_help;
    document.getElementById('login-error-restart').textContent = strings.login_restart;
    const welcome = document.querySelector('.guduu-mas-intro h1');
    if (welcome) welcome.replaceChildren(document.createTextNode(strings.welcome), document.createElement('br'), document.createTextNode('GuDuu'));
    const subtitle = document.querySelector('.guduu-mas-intro p');
    if (subtitle) subtitle.textContent = strings.tagline;
    const pause = document.querySelector('.binary-motion-label');
    if (pause) pause.textContent = strings.pause;
    const label = document.querySelector('label[for="guduu-language"]');
    if (label) label.textContent = strings.language;
})();
