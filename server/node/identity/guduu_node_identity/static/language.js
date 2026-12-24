// SPDX-FileCopyrightText: 2026 GUDUUOS INC.
// SPDX-License-Identifier: AGPL-3.0-only
const language = document.querySelector('.auth-language select');
if (language) {
    language.addEventListener('change', () => language.form.requestSubmit());
}

// Block repeated submissions while the browser waits for the next document.
// Keep the original form fields enabled so CSRF and verification values are posted.
const pendingForms = new Map();
for (const form of document.querySelectorAll('form[data-busy-label]')) {
    form.addEventListener('submit', (event) => {
        if (pendingForms.has(form)) {event.preventDefault(); return;}
        const button = event.submitter || form.querySelector('button[type="submit"]');
        if (!button) return;
        pendingForms.set(form, {button, label: button.textContent});
        button.disabled = true;
        button.textContent = form.dataset.busyLabel;
        form.setAttribute('aria-busy', 'true');
    });
}
// A page restored with Back must not retain a disabled submit button.
window.addEventListener('pageshow', () => {
    for (const [form, {button, label}] of pendingForms) {
        button.disabled = false;
        button.textContent = label;
        form.removeAttribute('aria-busy');
    }
    pendingForms.clear();
});

// Continue an explicit Universe connection on this origin, preserving CSRF.
// Invitation codes never enter the request URL or browser persistent storage.
const serverConnect = document.querySelector('form[data-server-connect]');
if (serverConnect) {
    const fragment = new URLSearchParams(window.location.hash.slice(1));
    const invitation = fragment.get('invitation');
    window.history.replaceState(null, '', window.location.pathname + window.location.search);
    const field = serverConnect.querySelector('[name="server_invitation"]');
    if (field && invitation && /^server_invitation_v1\.[A-Za-z0-9_-]{43}$/.test(invitation)) field.value = invitation;
    if (!field || field.value) serverConnect.requestSubmit();
}
// The server already validated the exact registered callback. A normal GET
// avoids carrying a cross-site POST redirect chain into the target's cookies.
const federationReturn = document.querySelector('a[data-federation-return]');
if (federationReturn) window.location.replace(federationReturn.href);
