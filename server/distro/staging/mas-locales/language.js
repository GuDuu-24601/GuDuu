// Copyright (c) 2026 GUDUUOS INC. SPDX-License-Identifier: AGPL-3.0-only
// Preference only; authentication cookies and OAuth parameters stay untouched.
const picker = document.getElementById('guduu-language');
if (picker) {
    const allowed = ['zh-TW', 'ja', 'en', 'ko'];
    const detected = document.documentElement.lang;
    const language = detected.toLowerCase().startsWith('zh') ? 'zh-TW' : detected;
    document.documentElement.lang = language;
    picker.value = allowed.includes(language) ? language : 'en';
    picker.addEventListener('change', () => {
        if (!allowed.includes(picker.value)) return;
        document.cookie = `guduu_language=${picker.value}; Path=/; Max-Age=31536000; Secure; SameSite=Lax`;
        const url = new URL(window.location.href);
        url.searchParams.set('ui_locales', picker.value);
        window.location.replace(url.href);
    });
}

// One authorization decision per page. Keep native POST fields (including a
// named submitter) intact; never replay a request or move OAuth state elsewhere.
(() => {
    if (!/^\/consent\/[^/]+$/.test(window.location.pathname)) return;
    const forms = [...document.querySelectorAll('form')].filter(form => form.method.toLowerCase() === 'post');
    let submitting = false;
    const buttons = forms.flatMap(form => [...form.querySelectorAll('button[type="submit"], button:not([type]), input[type="submit"]')]);
    const originalAria = buttons.map(button => button.getAttribute('aria-disabled'));
    for (const form of forms) {
        form.addEventListener('submit', event => {
            if (submitting) {event.preventDefault(); return;}
            if (event.defaultPrevented) return;
            submitting = true;
            forms.forEach(item => item.setAttribute('aria-busy', 'true'));
            buttons.forEach(button => button.setAttribute('aria-disabled', 'true'));
        });
    }
    window.addEventListener('pageshow', () => {
        submitting = false;
        forms.forEach(form => form.removeAttribute('aria-busy'));
        buttons.forEach((button, index) => {
            const value = originalAria[index];
            if (value === null) button.removeAttribute('aria-disabled');
            else button.setAttribute('aria-disabled', value);
        });
    });
})();

// A verified identity handoff may encounter another account's browser cookie.
// Submit only the server-rendered account-selection form, once, preserving its
// original CSRF and post-logout action. This does not accept an OAuth grant.
const accountSelection = document.querySelector('[data-guduu-account-selection] form');
if (accountSelection && accountSelection.method.toLowerCase() === 'post') {
    const submitter = accountSelection.querySelector('button[type="submit"], button:not([type]), input[type="submit"]');
    if (submitter) accountSelection.requestSubmit(submitter);
}
