# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Existing chat actions; authentication and transaction boundaries remain in routes."""
from guduu_personal.execution import execution_trace as _trace


@_trace.timed("account_action")
def handle(host, c, actor, a, body, action, preference_models):
    if action == "avatar":
        if set(body) != {"action", "revision", "image"}:
            raise host.Rejected("INVALID_REQUEST")
        try:
            image = host.personal_avatar.normalize(body["image"])
        except Exception:
            raise host.Rejected("INVALID_REQUEST") from None
        a.update(avatar_png=image, revision=host.uuid.uuid4().hex)
        host.save(c, actor, a)
        return host.jsonify(host.snapshot(c, actor))
    if str(action).startswith("cooperation_"):
        host.cooperation.mutate(host, c, actor, a, body)
        return host.jsonify(host.snapshot(c, actor))
    if host.natural_memory.enabled(actor, host.KEY, host.SERVER, a) and str(
        action
    ).startswith("memory_"):
        raise host.Rejected("INVALID_REQUEST")
    if host.account_actions.supports(action):
        return host.jsonify(host.account_actions.handle(host, c, actor, a, body))
    if action in host.memory_actions.ACTIONS:
        return host.jsonify(
            host.action_protocol.invoke(
                host,
                actor,
                body,
                host.memory_actions.handle,
                transaction=c,
                account=a,
                capacity=lambda: host.personal_memory_capacity(actor, a),
            )
        )
    if action == "ai_data_consent":
        from guduu_personal.accounts import ai_data_notice

        return host.jsonify(ai_data_notice.update(host, c, actor, a, body))
    if action in ("model_preferences", "model_consent"):
        return host.jsonify(
            host.model_access.update_preferences(
                host, c, actor, a, body, models=preference_models
            )
        )
    if action == "settings" and host.node_mode.SELF_HOSTED:
        if c.execute(
            "SELECT 1 FROM turns WHERE actor=? AND status='pending'", (actor,)
        ).fetchone():
            raise host.Rejected("CHANGED", 409)
        try:
            settings = host.node_mode.custom_settings(body, a, host.PROVIDERS)
        except ValueError as exc:
            raise host.Rejected(str(exc)) from None
        changed = any(
            a.get(k) != settings[k]
            for k in ("source", "provider", "provider_endpoint", "model", "key")
        )
        a.update(settings, revision=host.uuid.uuid4().hex)
        if changed:
            a["thread"] = host.uuid.uuid4().hex
        host.save(c, actor, a)
        host.ensure_thread(c, actor, a)
        return host.jsonify(host.snapshot(c, actor))
    if action == "settings":
        common = {"action", "revision", "enabled", "source"}
        if set(body) not in (common, common | {"selection", "platform_model"}):
            raise host.Rejected("INVALID_REQUEST")
        if (
            body.get("source") != "platform"
            or type(body.get("enabled")) != bool
            or body.get("selection", "auto") != "auto"
            or body.get("platform_model", "") != ""
        ):
            raise host.Rejected("INVALID_SETTINGS")
        # After a withdrawal, only the AI data notice may switch Main AI on again.
        if body["enabled"] and a.get("ai_data_withdrawn"):
            raise host.Rejected("AI_DATA_CONSENT_REQUIRED", 409)
        # Existing provider/model/key fields remain encrypted and unused.
        a.update(source="platform", enabled=body["enabled"], revision=host.uuid.uuid4().hex)
        host.save(c, actor, a)
        host.ensure_thread(c, actor, a)
        c.execute(
            "UPDATE turns SET status='discarded' WHERE actor=? AND status='pending'",
            (actor,),
        )
        return host.jsonify(host.snapshot(c, actor))
    if action == "delete_thread":
        if (
            set(body) != {"action", "revision", "thread", "previous_title", "consent"}
            or body["consent"] is not True
            or type(body["thread"]) != str
            or type(body["previous_title"]) != str
        ):
            raise host.Rejected("INVALID_REQUEST")
        if c.execute(
            "SELECT 1 FROM deleted_conversations WHERE actor=? AND id=?",
            (actor, body["thread"]),
        ).fetchone():
            return host.jsonify(host.snapshot(c, actor))
        meta = host.thread_meta(c, actor, body["thread"])
        primary = c.execute(
            "SELECT id FROM conversations WHERE actor=? ORDER BY created,id LIMIT 1",
            (actor,),
        ).fetchone()["id"]
        if body["thread"] == primary or meta.get("title", "") != body["previous_title"]:
            raise host.Rejected("CHANGED", 409)
        if c.execute(
            "SELECT 1 FROM turns WHERE actor=? AND status='pending'", (actor,)
        ).fetchone():
            raise host.Rejected("CHANGED", 409)
        # Logical deletion: keep task provenance and explicitly retained memory records.
        # Search/artifact navigation joins conversations, so deleted topics disappear there too.
        c.execute(
            "INSERT INTO deleted_conversations VALUES (?,?,?)",
            (actor, body["thread"], host.time.time()),
        )
        c.execute(
            "DELETE FROM conversations WHERE actor=? AND id=?", (actor, body["thread"])
        )
        from guduu_personal.prompts import prompt_amplifier_api

        prompt_amplifier_api.redact_thread(host, c, actor, body["thread"])
        if a["thread"] == body["thread"]:
            a.update(thread=primary, revision=host.uuid.uuid4().hex)
            host.save(c, actor, a)
        return host.jsonify(host.snapshot(c, actor))
    if action == "rename_thread":
        if set(body) != {"action", "revision", "thread", "title", "previous_title"} or any(
            type(body[k]) != str for k in ("thread", "title", "previous_title")
        ):
            raise host.Rejected("INVALID_REQUEST")
        title = body["title"].strip()
        if (
            not title
            or len(title) > 80
            or any(ord(ch) < 32 or ord(ch) == 127 for ch in title)
        ):
            raise host.Rejected("INVALID_REQUEST")
        meta = host.thread_meta(c, actor, body["thread"])
        if meta.get("title", "") != body["previous_title"]:
            raise host.Rejected("CHANGED", 409)
        meta["title"] = title
        meta["title_source"] = "manual"
        # Cosmetic metadata only: preserve conversation ordering, active runs and context revisions.
        c.execute(
            "UPDATE conversations SET document=? WHERE actor=? AND id=?",
            (host.seal(actor, "thread:" + body["thread"], meta), actor, body["thread"]),
        )
        return host.jsonify(host.snapshot(c, actor))
    if action in ("restart", "select"):
        expected = (
            {"action", "revision"}
            if action == "restart"
            else {"action", "revision", "thread"}
        )
        if set(body) != expected:
            raise host.Rejected("INVALID_REQUEST")
        if action == "select":
            if type(body["thread"]) != str:
                raise host.Rejected("INVALID_REQUEST")
            host.thread_meta(c, actor, body["thread"])
            target = body["thread"]
        else:
            if (
                c.execute(
                    "SELECT count(*) FROM conversations WHERE actor=?", (actor,)
                ).fetchone()[0]
                >= 200
            ):
                raise host.Rejected("HISTORY_LIMIT", 409)
            target = host.uuid.uuid4().hex
        a.update(thread=target, revision=host.uuid.uuid4().hex)
        host.save(c, actor, a)
        host.ensure_thread(c, actor, a)
        return host.jsonify(host.snapshot(c, actor))
    return None
