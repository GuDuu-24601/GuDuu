# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Browser WebAuthn ceremonies reuse the existing Identity/OIDC continuation."""
import json
from flask import request, session, jsonify, abort, redirect
from .passkeys import Passkeys, failure

def mount(app, engine, settings, origin, *, current_address, check_csrf, csrf_token, page, now, store, submitted_flow, complete_primary, federation_store, login_path):
    keys = Passkeys(engine, origin, settings.session_secret)
    def same_origin():
        if request.host_url.rstrip("/") != keys.origin:
            abort(403)
        if request.method == "POST" and request.headers.get("Origin") != keys.origin:
            abort(403)
    def owner():
        address = current_address()
        if not address or (federation_store and federation_store.is_external(address)):
            abort(403)
        if type(session.get("auth_time")) is not int or not 0 <= now()-session["auth_time"] <= 300:
            abort(403)
        return address
    def native_owner(address):
        # Optional native binding guard, in addition to fresh browser authentication.
        # A native client must not bind a credential to a different signed-in account.
        expected = request.form.get("expected_number")
        if expected is not None:
            account = store.account_by_number(expected)
            if not account or account.address != address:
                abort(403)

    def rate():
        if store.hit_rate("passkeys|" + (request.remote_addr or ""), 600, now()) > 60:
            abort(429)

    @app.get("/account/passkeys")
    def passkey_settings():
        same_origin()
        address = current_address()
        if not address or type(session.get("auth_time")) is not int or not 0 <= now()-session["auth_time"] <= 300:
            session["passkey_manage"] = True
            return redirect(login_path)
        owner()
        return page("passkeys.html", passkeys=keys.list(address), passkey_account=store.account_by_address(address), account_security=True)

    @app.post("/passkeys/<kind>/options")
    def passkey_options(kind):
        same_origin(); check_csrf(); rate()
        if kind not in ("register", "login"):
            abort(404)
        address = owner() if kind == "register" else ""
        if kind == "register": native_owner(address)
        flow, context = submitted_flow()
        if kind == "login" and not flow:
            context = {k:v for k,v in {"resume":session.get("resume"), "created_at":session.get("resume_created_at"), "required_after":session.get("login_required_after")}.items() if v is not None}
        account = store.account_by_address(address) if address else None
        return jsonify(keys.begin(kind, csrf_token(), now(), address=address, name=account.email or account.display_name if account else "", context=context))

    @app.post("/passkeys/<kind>/finish")
    def passkey_finish(kind):
        same_origin(); check_csrf(); rate()
        if kind not in ("register", "login"):
            abort(404)
        address = owner() if kind == "register" else ""
        if kind == "register": native_owner(address)
        try:
            response = json.loads(request.form.get("credential", ""))
        except ValueError:
            raise failure()
        address, context = keys.finish(request.form.get("challenge_id", ""), csrf_token(), kind, response, now(), address=address)
        if kind == "register":
            store.record_event("passkey.add", subject=address, ip=request.remote_addr or "", ok=True, now=now())
            return redirect("/account/passkeys", code=303)
        return complete_primary(store.account_by_address(address), context)

    @app.post("/account/passkeys/remove")
    def passkey_remove():
        same_origin(); check_csrf(); rate()
        address = owner()
        account = store.account_by_address(address)
        if not account.email:  # Email recovery must remain available.
            abort(403)
        keys.remove(address, request.form.get("credential_id", ""))
        store.record_event("passkey.remove", subject=address, ip=request.remote_addr or "", ok=True, now=now())
        return redirect("/account/passkeys", code=303)
