// SPDX-FileCopyrightText: 2026 GUDUUOS INC.
// SPDX-License-Identifier: AGPL-3.0-only
"use strict";
(() => {
  const decode = value => Uint8Array.from(atob(value.replace(/-/g, "+").replace(/_/g, "/").padEnd(Math.ceil(value.length / 4) * 4, "=")), c => c.charCodeAt(0));
  const encode = value => btoa(String.fromCharCode(...new Uint8Array(value))).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
  document.querySelectorAll("form[data-passkey]").forEach(form => {
    const button = form.querySelector("button");
    if (!window.PublicKeyCredential || !navigator.credentials) { button.disabled = true; return; }
    form.addEventListener("submit", async event => {
      event.preventDefault();
      if (button.disabled) return;
      button.disabled = true;
      const status = form.querySelector("[data-passkey-status]");
      status.textContent = "";
      try {
        const kind = form.dataset.passkey;
        const response = await fetch("/passkeys/" + kind + "/options", {method: "POST", body: new URLSearchParams(new FormData(form)), credentials: "same-origin", headers: {"Accept": "application/json"}});
        if (!response.ok) throw new Error("options");
        const options = await response.json();
        const publicKey = options.publicKey;
        publicKey.challenge = decode(publicKey.challenge);
        if (kind === "register") {
          publicKey.user.id = decode(publicKey.user.id);
          publicKey.excludeCredentials = (publicKey.excludeCredentials || []).map(item => ({...item, id: decode(item.id)}));
        }
        const credential = kind === "register" ? await navigator.credentials.create({publicKey}) : await navigator.credentials.get({publicKey});
        if (!credential) throw new Error("cancelled");
        const result = {id: credential.id, rawId: encode(credential.rawId), type: credential.type, response: {clientDataJSON: encode(credential.response.clientDataJSON)}};
        if (kind === "register") {
          result.response.attestationObject = encode(credential.response.attestationObject);
          result.response.transports = credential.response.getTransports ? credential.response.getTransports() : [];
        } else {
          result.response.authenticatorData = encode(credential.response.authenticatorData);
          result.response.signature = encode(credential.response.signature);
          result.response.userHandle = credential.response.userHandle ? encode(credential.response.userHandle) : null;
        }
        for (const [name, value] of Object.entries({challenge_id: options.challenge_id, credential: JSON.stringify(result)})) {
          const input = document.createElement("input"); input.type = "hidden"; input.name = name; input.value = value; form.appendChild(input);
        }
        HTMLFormElement.prototype.submit.call(form);
      } catch (_) {
        status.textContent = form.closest("[data-passkey-root]").dataset.error;
        button.disabled = false;
      }
    });
  });
})();
