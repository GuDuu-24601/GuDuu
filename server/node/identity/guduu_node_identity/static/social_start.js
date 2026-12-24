// SPDX-FileCopyrightText: 2026 GUDUUOS INC.
// SPDX-License-Identifier: AGPL-3.0-only
// Prepare a browser-bound transaction without replacing the original login form.
(() => {
    const forms = [...document.querySelectorAll('form[data-social-start]')];
    const buttons = forms.map(form => form.querySelector('button[type="submit"]'));
    const original = buttons.map(button => ({disabled: button.disabled, children: [...button.childNodes]}));
    const error = document.querySelector('[data-social-error]');
    let pending;
    function restore() {
        pending?.abort();
        pending = undefined;
        buttons.forEach((button, index) => {
            button.disabled = original[index].disabled;
            button.replaceChildren(...original[index].children);
            forms[index].removeAttribute('aria-busy');
        });
    }
    forms.forEach((form, index) => form.addEventListener('submit', async event => {
        event.preventDefault();
        if (pending || original[index].disabled) return;
        const controller = new AbortController();
        pending = controller;
        error.hidden = true;
        buttons.forEach(button => {button.disabled = true;});
        buttons[index].textContent = form.dataset.connecting;
        form.setAttribute('aria-busy', 'true');
        const timer = setTimeout(() => controller.abort(), 15000);
        try {
            const action = new URL(form.action);
            if (action.origin !== window.location.origin) throw new Error('Invalid origin');
            const response = await fetch(action.href, {
                method: 'POST', credentials: 'same-origin', redirect: 'error',
                headers: {Accept: 'application/json'}, body: new FormData(form), signal: controller.signal,
            });
            if (!response.ok) throw new Error('Unable to prepare sign-in');
            const payload = await response.json();
            const destination = new URL(payload.continuation);
            if (destination.protocol !== 'https:' || destination.username || destination.password) throw new Error('Invalid destination');
            if (pending !== controller || controller.signal.aborted) return;
            // Same-origin response is complete, so this is a fresh top-level GET.
            window.location.assign(destination.href);
        } catch {
            if (pending !== controller) return;
            restore();
            error.textContent = form.dataset.failure;
            error.hidden = false;
        } finally {
            clearTimeout(timer);
        }
    }));
    document.addEventListener('submit', event => {
        if (!forms.includes(event.target)) restore();
    });
    window.addEventListener('pagehide', restore);
    window.addEventListener('pageshow', restore);
})();
