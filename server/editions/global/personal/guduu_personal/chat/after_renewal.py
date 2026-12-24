# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Existing chat actions; authentication and transaction boundaries remain in routes."""
from guduu_personal.execution import execution_trace as _trace


@_trace.timed("request_checks")
def handle(host, actor, body, action):
    from guduu_personal.execution import chat_dispatch

    session_handler = chat_dispatch.session_handler(
        action, include_room_memory=host.ROOM_MEMORY_SUPPORTED
    )
    if session_handler is not None:
        return host.jsonify(session_handler(host, actor, body))
    if action in ("local_coding_scope", "terminal_channel_context"):
        from guduu_personal.terminal import terminal_collaboration

        result = terminal_collaboration.handle(host, actor, body)
        if action == "terminal_channel_context":
            return host.jsonify(result)
        with host.database() as c:
            return host.jsonify(host.snapshot(c, actor))
    if action in ("gemini_cli_state", "gemini_cli_generate"):
        from guduu_personal.terminal import gemini_cli_account

        handler = (
            gemini_cli_account.state
            if action == "gemini_cli_state"
            else gemini_cli_account.generate
        )
        return host.jsonify(handler(host, actor, body))
    if action == "local_coding_recheck":
        from guduu_personal.terminal import local_coding

        return host.jsonify(
            local_coding.generate(
                host,
                actor,
                {**body, "action": "local_coding_decide"},
                recover=True,
            )
        )
    if action == "local_coding_decide":
        from guduu_personal.terminal import local_coding

        if host.request.headers.get("Accept") == "text/event-stream":
            from terminal_stream import stream_response

            return stream_response(
                lambda emit: host.jsonify(
                    local_coding.generate(host, actor, body, on_delta=emit)
                )
            )
        return host.jsonify(local_coding.generate(host, actor, body))
    if str(action).startswith("coding_"):
        from guduu_personal.terminal import cloud_coding

        coding_result = cloud_coding.handle(host, actor, body)
        return host.jsonify(
            coding_result if action == "coding_tool" else {"coding": coding_result}
        )
    if action == "free_claim":
        if set(body) != {"action", "revision", "claim_day"}:
            raise host.Rejected("INVALID_REQUEST")
        with host.database() as c:
            a = host.account(c, actor)
            if body["revision"] != a["revision"]:
                raise host.Rejected("CHANGED", 409)
            # A saved product gift policy owns daily claims; otherwise the
            # free-allowance wallet keeps its existing claim path.
            if host.daily_claims.enabled(host.ROOT):
                try:
                    host.daily_claims.claim(
                        host.ROOT,
                        actor,
                        body["claim_day"],
                        100 if a.get("free_registration_gift") else 0,
                    )
                except host.model_access.UsageError as exc:
                    raise host.Rejected(str(exc), 409) from None
            else:
                if not host.free_allowance.enabled():
                    raise host.Rejected("MODEL_FREE_UNAVAILABLE", 409)
                store = host.free_allowance.wallet(host.ROOT, actor)
                store.initialize(actor, 100 if a.get("free_registration_gift") else 0)
                try:
                    store.claim(actor, body["claim_day"])
                except host.model_access.UsageError as exc:
                    raise host.Rejected(str(exc), 409) from None
            result = host.snapshot(c, actor)
        return host.jsonify(result)
    return None


@_trace.timed("request_checks")
def handle_features(host, actor, body, action):
    from guduu_personal.execution import chat_dispatch

    from guduu_personal.goals import task_sharing

    if action == "send" and task_sharing.parse(body.get("text")) is not None:
        return host.jsonify(task_sharing.handle(host, actor, body))
    feature_handler = chat_dispatch.feature_handler(action)
    if feature_handler is not None:
        return host.jsonify(feature_handler(host, actor, body))
    if action == "avatar_profile_save":
        raise host.Rejected("PROFILE_USE_CHAT", 409)
    if action == "avatar_profile_read":
        if host.os.environ.get("PERSONAL_AVATAR_PROFILE") != "1":
            raise host.Rejected("FEATURE_NOT_ENABLED", 409)
        return host.jsonify(host.avatar_profile.handle(host, actor, body))
    if action in ("private_task_route", "private_task_create"):
        from guduu_personal.goals import private_task_routing

        return host.jsonify(
            (
                private_task_routing.plan
                if action == "private_task_route"
                else private_task_routing.create
            )(host, actor, body)
        )
    if action in ("cooperation_authorize", "cooperation_revoke"):
        raise host.Rejected(
            "ACTION_RETIRED", 409
        )  # Basic channel participation no longer uses expiring grants.
    if str(action).startswith("attachment_"):
        return host.jsonify(host.attachments.handle(host, actor, body))
    if str(action).startswith("subscription_"):
        return host.jsonify(host.stripe_billing.handle(host, actor, body))
    if action == "models":
        if set(body) != {"action", "revision"}:
            raise host.Rejected("INVALID_REQUEST")
        models = host.platform_request(
            host.platform_settings(actor, host.uuid.uuid4().hex), "/models"
        )
        with host.database() as c:
            result = host.snapshot(c, actor)
        result["platform_models"] = models["models"]
        return host.jsonify(result)
    if str(action).startswith("proposal_"):
        return host.jsonify(host.draft_pr.handle(host, actor, body))
    if str(action).startswith("github_"):
        return host.jsonify(host.github_connection.handle(host, actor, body))
    if str(action).startswith("import_"):
        return host.jsonify(host.memory_import.handle(host, actor, body))
    return None
