# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Finalize traces and authenticated reply delivery after the turn commits."""


def finish(host, actor, identity, status, result, capture_replay, current_actor, doc, resuming, thread, a):
    completion_replay = host.execution_replay.resume(host, actor, identity)
    try:
        host.execution_replay.finish(status)
    finally:
        host.execution_replay.end(completion_replay)
    if result is not None and capture_replay:
        with host.database(readonly=True) as c:
            replay_state = host.execution_replay.statuses(c, actor).get(identity)
        for item in result["turns"]:
            if item["id"] == identity:
                item["execution_replay"] = replay_state
    completion_trace = host.execution_trace.begin(host, actor, identity)
    try:
        host.execution_trace.emit("request_finished", status=status)
    finally:
        host.execution_trace.end(completion_trace)
    if current_actor is None:
        # The reply is saved, but this request's sign-in could not be confirmed again
        # (usually a token renewed during generation). Clients treat this as an
        # unknown outcome and read the conversation back; nothing is sent twice.
        raise host.Rejected("RESULT_READ_REQUIRED", 503)
    if current_actor != actor:
        raise host.Rejected("LOGIN_REQUIRED", 401)
    # Only a fresh human send can continue an already confirmed task. Reads,
    # budget recovery and route previews never dispatch a follow-up.
    route = doc.get("task_route", {})
    if (
        status == "succeeded"
        and not resuming
        and route.get("followup")
        and route.get("kind") == "existing"
    ):
        from guduu_personal.channel import private_task_bridge

        try:
            result = private_task_bridge.handoff(
                host,
                actor,
                {
                    "action": "private_task_handoff",
                    "revision": a["revision"],
                    "thread": thread,
                    "turn": identity,
                    "room": route["room"],
                    "consent": True,
                },
            )
        except (host.Rejected, host.httpx.HTTPError):
            # The durable turn/link remains the recovery source; never resend here.
            with host.database() as c:
                saved_row = c.execute(
                    "SELECT * FROM turns WHERE actor=? AND id=?", (actor, identity)
                ).fetchone()
                if saved_row:
                    saved = host.unseal(actor, identity, saved_row["document"])
                    saved["task_phase"] = "unconfirmed"
                    c.execute(
                        "UPDATE turns SET document=? WHERE actor=? AND id=?",
                        (host.seal(actor, identity, saved), actor, identity),
                    )
                result = host.snapshot(c, actor)
    return host.jsonify(result)
