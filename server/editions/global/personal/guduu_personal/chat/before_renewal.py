# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Existing chat actions; authentication and transaction boundaries remain in routes."""
from guduu_personal.execution import execution_trace as _trace


@_trace.timed("request_checks")
def handle(host, actor, body, action):
    if action == "privacy_av_attach":
        from guduu_personal.privacy import privacy_av_review

        return host.jsonify(privacy_av_review.attach(host, actor, body))
    if action in ("privacy_av_prepare", "privacy_av_status", "privacy_av_confirm"):
        from guduu_personal.privacy import privacy_av_review

        return host.jsonify(privacy_av_review.handle(host, actor, body))
    if action in (
        "privacy_office_prepare",
        "privacy_office_status",
        "privacy_office_confirm",
        "privacy_office_attach",
    ):
        from guduu_personal.privacy import privacy_office_review

        return host.jsonify(privacy_office_review.handle(host, actor, body))
    if action == "privacy_media_attach":
        from guduu_personal.privacy import privacy_media_review

        return host.jsonify(privacy_media_review.attach(host, actor, body))
    if action in ("privacy_media_prepare", "privacy_media_confirm", "privacy_media_status"):
        from guduu_personal.privacy import privacy_media_review

        return host.jsonify(privacy_media_review.handle(host, actor, body))
    if action in ("privacy_pair_begin", "privacy_pair_activate", "privacy_pair_revoke", "privacy_enroll_begin", "privacy_enroll_activate"):
        return host.jsonify(host.privacy_pairing.handle(host, actor, body))
    if action in ("execution_replay", "execution_replay_delete"):
        return host.execution_replay.query(host, actor, body)
    if action == "execution_trace":
        return host.execution_trace.query(host, actor, body)
    if action == "approval_history":
        from guduu_personal.execution import approval_history

        return host.jsonify(approval_history.page(host, actor, body))
    if action == "goal_heartbeat_history":
        if (
            set(body) != {"action", "revision", "goal", "before"}
            or not host.idea_board.valid_id(body["goal"])
            or (
                body["before"] is not None
                and (
                    type(body["before"]) not in (int, float)
                    or not host.math.isfinite(body["before"])
                )
            )
        ):
            raise host.Rejected("INVALID_REQUEST")
        with host.database() as c:
            if not host.goal_automation.load(host, c, actor, body["goal"])[0]:
                raise host.Rejected("NOT_FOUND", 404)
            result = host.goal_heartbeat.history(c, actor, body["goal"], body["before"])
            if host.identify() != actor:
                raise host.Rejected("LOGIN_REQUIRED", 401)
            return host.jsonify({"goal_heartbeat_history": result})
    if action in ("privacy_confirm", "privacy_refresh", "privacy_cancel"):
        from guduu_personal.connectors import connector_retry
        recovery = connector_retry.resolve(host, actor, body)
        if recovery is not None:
            return recovery
    if action in ("goal_read_resume", "goal_summary_resume"):
        return host.jsonify(host.connection_tasks.handle(host, actor, body))
    if action in ("gmail_send", "gmail_check"):
        return host.jsonify(host.action_protocol.resolve(action)(host, actor, body))
    from guduu_personal.execution import chat_dispatch

    connector_handler = chat_dispatch.connector_handler(action)
    if connector_handler is not None:
        return host.jsonify(connector_handler(host, actor, body))
    if action == "identity_label":
        # Read only the owner's name: no snapshot, thread, renewal, model or task.
        if set(body) != {"action", "revision"}:
            raise host.Rejected("INVALID_REQUEST")
        with host.database(readonly=True) as c:
            row = c.execute("SELECT document FROM accounts WHERE actor=?", (actor,)).fetchone()
            name = (
                host.unseal(actor, "account", row["document"]).get("name", "GuDuu")
                if row
                else "GuDuu"
            )
        if host.identify() != actor:
            raise host.Rejected("LOGIN_REQUIRED", 401)
        return host.jsonify(name=name or "GuDuu")
    # Draft-only proposals do not touch GitHub or send a chat turn.
    if action in ("amplify", "amplify_status", "amplify_context", "amplify_context_check"):
        from guduu_personal.prompts import prompt_amplifier_api

        result = prompt_amplifier_api.handle(host, actor, body)
        if host.identify() != actor:
            raise host.Rejected("LOGIN_REQUIRED", 401)
        return host.jsonify(result)
    return None
