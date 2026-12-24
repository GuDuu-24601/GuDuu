# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Recheck sources and commit a turn before authenticated reply delivery."""

from . import completion


def finish(
    a,
    actor,
    candidates,
    capture_replay,
    client_surface,
    doc,
    generation_context,
    host,
    identity,
    natural,
    resuming,
    retry,
    run_binding,
    status,
    text,
    thread,
    tool_data,
):
    try:
        current_actor = host.identify()
    except host.Rejected:
        current_actor = None
    with host.database() as c:
        latest = host.account(c, actor)
        row = c.execute(
            "SELECT status FROM turns WHERE actor=? AND id=?", (actor, identity)
        ).fetchone()
        if row["status"] != "pending":
            status = row["status"]
        elif (
            latest.get("skills_revision", 0) != doc.get("skills_revision", 0)
            or latest.get("rules_revision", 0) != doc.get("rules_revision", 0)
            or host.binding(latest) != run_binding
            or not latest["enabled"]
            or latest.get("memory_revision", 0) != doc["memory_revision"]
        ):
            status = "discarded"
        if (status == "succeeded" and doc.get("memory_refs")
                and not host.memory_views.current_references(
                    latest, doc["memory_refs"], natural=natural
                )):
            status = "discarded"
        if doc.get("private_memory_sources") and len(
            host.private_chat_context.available_sources(
                host, c, actor, latest, doc["private_memory_sources"], natural
            )
        ) != len(doc["private_memory_sources"]):
            status = "discarded"
        if (
            doc.get("github_source")
            and latest.get("github_connection", {}).get("revision", "")
            != doc["github_source"]["revision"]
        ):
            status = "discarded"
        if "mcp_revision" in doc and latest.get("mcp_revision", "") != doc["mcp_revision"]:
            status = "discarded"
        if "x_connection_binding" in doc:
            from guduu_personal.connectors import x_connection

            if x_connection.binding(latest) != doc["x_connection_binding"]:
                status = "discarded"
        if "slack_connection_binding" in doc:
            from guduu_personal.connectors import slack_connection

            if slack_connection.binding(latest) != doc["slack_connection_binding"]:
                status = "discarded"
        if "dropbox_connection_binding" in doc:
            from guduu_personal.connectors import dropbox_connection

            if dropbox_connection.binding(latest) != doc["dropbox_connection_binding"]:
                status = "discarded"
        if "notion_connection_binding" in doc:
            from guduu_personal.connectors import notion_connection

            if notion_connection.binding(latest) != doc["notion_connection_binding"]:
                status = "discarded"
        if "google_connection_binding" in doc:
            from guduu_personal.connectors import google_connection

            if google_connection.binding(latest) != doc["google_connection_binding"]:
                status = "discarded"
        if (
            doc.get("github_connection_binding")
            and host.github_connection.conversation_binding(latest)
            != doc["github_connection_binding"]
        ):
            status = "discarded"
        if (
            natural
            and status == "succeeded"
            and host.natural_memory.state(latest)["epoch"] != doc.get("natural_epoch")
        ):
            status = "discarded"
        if (status == "succeeded"
                and (doc.get("connection_task_result") or {}).get("state") == "awaiting_summary"
                and not host.connection_tasks.current_delivery(
                    host, c, actor, doc["connection_task_id"], doc.get("connection_task_delivery", {})
                )):
            status = "discarded"
        goal_context_changed = False
        if status == "succeeded":
            safe_context, goal_context_changed = host.context_delivery.check(
                host,
                c,
                actor,
                latest,
                generation_context.association_candidates,
                generation_context.current_goals,
                natural,
                ideas=(tool_data or {}).get("ideas", []),
            )
            if not safe_context or not host.authorized_read_tools.fresh(
                host, c, actor, latest, doc.get("authorized_read_results", {})
            ):
                status = "discarded"
            elif goal_context_changed:
                doc["reply"] = (
                    doc.get("reply", "") + "\n\n" + host.context_delivery.notice(client_surface)
                )
                doc["goal_context_changed"] = True
                if doc.get("connection_task_id"):
                    doc["reply"] = doc["reply"].removesuffix("\n\n" + host.context_delivery.notice(client_surface))
        if status in ("budget_paused", "privacy_paused"):
            doc["budget_revision"] = latest["revision"]
            doc["budget_context"] = host.task_budget.account_fingerprint(latest)
        if (host.task_budget.enabled() and status in ("succeeded", "stopped", "discarded")
                and not host.free_allowance.isolated_source(host.ROOT, actor)):
            host.stripe_billing.store(host.ROOT).close_task(
                actor, identity, "complete" if status == "succeeded" else "cancelled"
            )
        if (host.task_budget.enabled() or host.privacy_tasks.enabled()) and status not in (
            "budget_paused",
            "privacy_paused",
        ):
            for field in (
                "budget_prepared",
                "budget_request",
                "budget_revision",
                "budget_context",
                "privacy_review",
            ):
                doc.pop(field, None)
            host.task_budget.cleanup(c, actor, identity)
        for field in ("partial_reply", "stream_scope"):
            doc.pop(field, None)
        if status not in ("budget_paused", "privacy_paused"):
            doc.pop("authorized_read_results", None)
        if status != "succeeded":
            doc.pop("reply", None)
        elif latest.get("suggestions_enabled", True) and candidates:
            before_memory = host.copy.deepcopy(latest)
            remembered, pending = host.memory.auto_extract(
                latest,
                candidates,
                text,
                identity,
                limit=host.personal_memory_capacity(actor, latest),
            )
            latest["memory_suggestions"] = latest.get("memory_suggestions", [])
            if remembered:
                host.history_continuity.record(latest, before_memory, thread, identity)
                doc["memory_revision"] = latest.get("memory_revision", 0)
            if remembered:
                doc["memory_receipt"] = (
                    "已從本次對話整理並儲存個人記憶，可在個性化中修改或刪除。"
                )
            latest["revision"] = host.uuid.uuid4().hex
            host.save(c, actor, latest)
        if doc.get("skill_draft_proposal") and status == "succeeded":
            from guduu_personal.execution import main_ai_tools

            main_ai_tools.settle(host, c, actor, latest, doc)
        if status == "succeeded":
            doc["association_receipt"] = host.conversation_associations.commit(
                host,
                c,
                actor,
                latest,
                thread,
                identity,
                doc.get("association_decision"),
                generation_context.association_candidates,
                natural,
            )
            from guduu_personal.discovery import idea_stage

            stage_decision = (doc.get("conversation_judgment") or {}).get("idea_stage")
            doc["idea_stage_receipt"] = idea_stage.apply(
                host, c, actor, text, stage_decision, generation_context.current_ideas
            )
            goal_decision = (
                None if stage_decision else (doc.get("conversation_judgment") or {}).get("goal")
            )
            if not goal_context_changed:
                doc["reply"] = host.native_capabilities.bind_goal_state_card(
                    doc.get("reply"), client_surface, goal_decision, generation_context.current_goals
                )
            pending_goal_card = host.native_capabilities.pending_goal_action(
                doc.get("reply"), client_surface, goal_decision=goal_decision
            )
            proposed_goal = (
                None
                if doc.get("connection_task_id")
                or doc.get("goal_execution_bound")
                or goal_context_changed
                or pending_goal_card
                or host.native_capabilities.pending_idea_action(
                    doc.get("reply"), client_surface
                )
                else goal_decision
            )
            accepted_goal = host.conversation_associations.goal_decision(
                proposed_goal,
                doc["association_receipt"],
                generation_context.association_candidates,
                generation_context.current_goals,
                doc.get("association_unrelated", False),
                generation_context.current_ideas,
            )
            if doc.get("connector_draft_source"):
                if accepted_goal != proposed_goal:
                    accepted_goal = None
                elif accepted_goal and accepted_goal["action"] == "create":
                    if any(
                        host.goal_followup.normalized(v["goal"]["title"])
                        == host.goal_followup.normalized(accepted_goal["title"])
                        for _, v in host.goal_followup.rows(host, c, actor)
                        if v.get("goal")
                    ):
                        accepted_goal = None
            if (
                not stage_decision
                and not goal_context_changed
                and not proposed_goal
                and not host.native_capabilities.pending_idea_action(
                    doc.get("reply"), client_surface
                )
            ):
                doc["idea_receipt"] = host.goal_followup.discover(
                    host,
                    c,
                    actor,
                    thread,
                    identity,
                    text,
                    (doc.get("conversation_judgment") or {}).get("idea"),
                )
            doc["goal_receipt"] = doc.get("connection_task_id") or host.goal_followup.apply(
                host, c, actor, thread, identity, text, accepted_goal
            )
            if (
                not doc.get("connection_task_id")
                and not doc.get("goal_execution_bound")
                and not goal_context_changed
                and not pending_goal_card
                and not host.native_capabilities.pending_idea_action(
                    doc.get("reply"), client_surface
                )
            ):
                doc["reply"] = host.goal_turn_receipts.render(
                    host, c, actor, doc, client_surface
                )
            if stage_decision:
                doc["reply"] = host.goal_turn_receipts.render(
                    host, c, actor, doc, client_surface
                )
            if (
                doc["goal_receipt"]
                and doc["association_receipt"]
                and doc["association_receipt"]["source"] == "goal:" + doc["goal_receipt"]
            ):
                # Preserve a confirmed link when this same transaction advances its goal.
                refreshed = next(
                    v
                    for v in host.conversation_associations.sources(
                        host, c, actor, latest, natural
                    )
                    if v["id"] == doc["association_receipt"]["source"]
                )
                c.execute(
                    "UPDATE personal_associations SET revision=? WHERE actor=? AND thread=? AND source=?",
                    (refreshed["revision"], actor, thread, refreshed["id"]),
                )
        doc.pop("association_decision", None)
        doc.pop("association_unrelated", None)
        if status == "succeeded" and host.feed_interests.retain(
            latest, doc.get("interest_candidates", []), doc.get("interest_epoch")
        ):
            host.save(c, actor, latest)
        doc.pop("interest_candidates", None)
        if retry and status not in ("succeeded", "budget_paused", "privacy_paused"):
            source = c.execute(
                "SELECT document FROM turns WHERE actor=? AND thread=? AND id=?",
                (actor, thread, retry["turn"]),
            ).fetchone()
            if source:
                original_doc = host.unseal(actor, retry["turn"], source["document"])
                original_entry = host.file_bundle.selected(original_doc, retry)
                if original_entry.get("retry_turn") == identity:
                    original_entry.pop("retry_turn", None)
                    c.execute(
                        "UPDATE turns SET document=? WHERE actor=? AND id=?",
                        (host.seal(actor, retry["turn"], original_doc), actor, retry["turn"]),
                    )
        c.execute(
            "UPDATE turns SET status=?,document=? WHERE actor=? AND id=?",
            (status, host.seal(actor, identity, doc), actor, identity),
        )
        if (
            status == "succeeded"
            and (doc.get("connection_task_result") or {}).get("state") == "awaiting_summary"
        ):
            host.connection_tasks.commit_reply(
                host,
                c,
                actor,
                doc["connection_task_id"],
                doc.get("reply", ""),
                doc.get("connection_task_delivery", {}),
            )
        host.goal_execution.reconcile(host, c, actor, identity)
        # Token rotation can invalidate this request while generation is in flight.
        # Preserve the completed result under its original encrypted owner; never
        # return it to an invalid/different identity. A later authenticated read
        # can recover it without repeating the model call or its charge.
        result = host.snapshot(c, actor) if current_actor == actor else None
    return completion.finish(
        host, actor, identity, status, result, capture_replay, current_actor, doc, resuming, thread, a
    )
