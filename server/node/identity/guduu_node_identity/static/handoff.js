// SPDX-FileCopyrightText: 2026 GUDUUOS INC.
// SPDX-License-Identifier: AGPL-3.0-only
// The server supplies the validated continuation. Keep a normal GET handoff:
// provider redirects from the original POST are restricted by form-action.
const destination = document.querySelector('a[data-federation-return]');
if (destination) {
    destination.hidden = true;
    setTimeout(() => {destination.hidden = false;}, 4000);
    window.location.replace(destination.href);
}
