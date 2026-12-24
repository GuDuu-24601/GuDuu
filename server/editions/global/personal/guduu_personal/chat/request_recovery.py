# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Handle recovery, duplicate sends and stop actions within the account transaction."""
from guduu_personal.execution import execution_trace as _trace


@_trace.timed("request_recovery")
def handle(host, c, actor, a, body, action, resuming, resume_doc):
    if action == "confirm_saved_wait_draft":
        host.saved_wait_draft.confirm(host, c, actor, a, body)
        if host.identify() != actor:
            raise host.Rejected("LOGIN_REQUIRED", 401)
        return host.jsonify(host.snapshot(c, actor)), body, action, resuming, resume_doc
    if action == "context_resume":
        from guduu_personal.context import context_recovery

        resume_doc = context_recovery.resume(host, c, actor, a, body)
        if resume_doc is None:
            return host.jsonify(host.snapshot(c, actor)), body, action, resuming, resume_doc
        body = dict(resume_doc["budget_request"])
        action = "send"
        resuming = True
    if action in ("privacy_confirm", "privacy_cancel", "privacy_refresh"):
        resume_doc = host.privacy_tasks.resume(host, c, actor, a, body)
        if resume_doc is None:
            return host.jsonify(host.snapshot(c, actor)), body, action, resuming, resume_doc
        body = {**resume_doc["budget_request"], "revision": a["revision"]}
        action = "send"
        resuming = True
    if action in ("budget_confirm", "budget_cancel", "budget_refresh"):
        if host.task_budget.enabled() and host.free_allowance.isolated_source(host.ROOT, actor):
            raise host.Rejected("MODEL_FUNDING_MISMATCH", 409)
        if not host.task_budget.enabled() or set(body) != (
            {"action", "revision", "thread", "id", "quote_id", "quote_revision"}
            if action == "budget_confirm"
            else {"action", "revision", "thread", "id"}
        ):
            raise host.Rejected("INVALID_REQUEST")
        if body["revision"] != a["revision"] or body["thread"] != a["thread"]:
            raise host.Rejected("CHANGED", 409)
        row = c.execute(
            "SELECT * FROM turns WHERE actor=? AND thread=? AND id=?",
            (actor, a["thread"], body["id"]),
        ).fetchone()
        if not row:
            raise host.Rejected("NOT_FOUND", 404)
        if row["status"] != "budget_paused":
            return host.jsonify(host.snapshot(c, actor)), body, action, resuming, resume_doc
        resume_doc = host.unseal(actor, row["id"], row["document"])
        if action == "budget_cancel":
            host.stripe_billing.store(host.ROOT).close_task(actor, row["id"], "cancelled")
            for field in (
                "budget_prepared",
                "budget_request",
                "budget_revision",
                "budget_context",
            ):
                resume_doc.pop(field, None)
            host.task_budget.cleanup(c, actor, row["id"])
            c.execute(
                "UPDATE turns SET status='stopped',document=? WHERE actor=? AND id=?",
                (host.seal(actor, row["id"], resume_doc), actor, row["id"]),
            )
            return host.jsonify(host.snapshot(c, actor)), body, action, resuming, resume_doc
        if resume_doc.get("budget_context") != host.task_budget.account_fingerprint(a):
            raise host.Rejected("TASK_CONTEXT_CHANGED", 409)
        if c.execute(
            "SELECT 1 FROM turns WHERE actor=? AND status='pending'", (actor,)
        ).fetchone():
            raise host.Rejected("NOT_READY", 409)
        if action == "budget_refresh":
            try:
                host.stripe_billing.store(host.ROOT).refresh_quote(actor, row["id"])
            except host.model_access.UsageError as exc:
                raise host.Rejected(str(exc), 409) from None
            return host.jsonify(host.snapshot(c, actor)), body, action, resuming, resume_doc
        from guduu_personal.billing.subscriptions import confirmation_audit

        try:
            host.stripe_billing.store(host.ROOT).confirm(
                actor,
                row["id"],
                body["quote_id"],
                body["quote_revision"],
                audit=confirmation_audit(host.request, "personal_budget_confirm"),
            )
        except host.model_access.UsageError as exc:
            raise host.Rejected(str(exc), 409) from None
        body = {**resume_doc["budget_request"], "revision": a["revision"]}
        action = "send"
        resuming = True
    if not resuming and action in ("send", "file_retry") and type(body.get("id")) == str:
        old = c.execute(
            "SELECT * FROM turns WHERE actor=? AND id=?", (actor, body["id"])
        ).fetchone()
        if old:
            doc = host.unseal(actor, old["id"], old["document"])
            if action == "file_retry":
                if old["thread"] != a["thread"] or doc.get("file_retry") != {
                    "turn": body.get("turn"),
                    "file_index": body.get("file_index"),
                }:
                    raise host.Rejected("REQUEST_CONFLICT", 409)
            elif (
                doc.get("continuation_of") != body.get("continuation_of")
                or old["thread"] != a["thread"]
                or type(body.get("text")) != str
                or doc["text"] != body["text"].strip()
                or doc.get(
                    "requested_attachments",
                    [f["id"] for f in doc.get("attachments", [])],
                )
                != body.get("attachments", [])
            ):
                raise host.Rejected("REQUEST_CONFLICT", 409)
            return host.jsonify(host.snapshot(c, actor)), body, action, resuming, resume_doc
    if action == "stop":
        if (
            set(body) != {"action", "revision", "thread", "id"}
            or type(body["thread"]) != str
            or type(body["id"]) != str
        ):
            raise host.Rejected("INVALID_REQUEST")
        row = c.execute(
            "SELECT status, document FROM turns WHERE actor=? AND thread=? AND id=?",
            (actor, body["thread"], body["id"]),
        ).fetchone()
        if not row:
            raise host.Rejected("NOT_FOUND", 404)
        if row["status"] == "budget_paused":
            # Same outcome as budget_cancel: the turn and its budget close together.
            paused_doc = host.unseal(actor, body["id"], row["document"])
            for field in (
                "budget_prepared",
                "budget_request",
                "budget_revision",
                "budget_context",
            ):
                paused_doc.pop(field, None)
            host.task_budget.cleanup(c, actor, body["id"])
            c.execute(
                "UPDATE turns SET status='stopped',document=? WHERE actor=? AND thread=? AND id=? AND status='budget_paused'",
                (host.seal(actor, body["id"], paused_doc), actor, body["thread"], body["id"]),
            )
        c.execute(
            "UPDATE turns SET status='stopped' WHERE actor=? AND thread=? AND id=? AND status IN ('pending','privacy_paused')",
            (actor, body["thread"], body["id"]),
        )
        if host.task_budget.enabled() and not host.free_allowance.isolated_source(host.ROOT, actor):
            host.stripe_billing.store(host.ROOT).close_task(actor, body["id"], "cancelled")
        return host.jsonify(host.snapshot(c, actor)), body, action, resuming, resume_doc
    return None, body, action, resuming, resume_doc
