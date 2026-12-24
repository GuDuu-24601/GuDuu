# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Select and persist routing judgment before replacing dialogue settings."""


def select(
    a,
    actor,
    client_surface,
    continuation,
    cooperation_mode,
    current_capabilities,
    current_goals,
    current_ideas,
    doc,
    explicit_goal,
    explicit_research,
    files,
    github_target,
    host,
    identity,
    meta,
    output_format,
    previous_plan,
    report_kind,
    resume_doc,
    resuming,
    routing_history,
    selected_skill,
    suggested_reactions,
    suggested_titles,
    text,
    thread,
):
    restore = host.goal_planning.restore_request(text)
    draft = None
    if not (files or output_format or github_target or report_kind or cooperation_mode):
        with host.database(readonly=True) as c:
            if restore:
                draft = host.goal_planning.restorable_preview(
                    host, c, actor, thread, restore[1]
                )
            else:
                draft = host.goal_planning.previous_preview(
                    host, c, actor, thread, identity
                )
    if resuming and "conversation_judgment" in resume_doc:
        judgment = resume_doc["conversation_judgment"]
        saved_reaction = host.conversation_judgment.message_reaction(
            resume_doc, "pending"
        )
        if saved_reaction:
            doc["message_reaction"] = saved_reaction
        if judgment is not None and not host.conversation_judgment.valid(judgment):
            raise RuntimeError("INVALID_JUDGMENT")
    else:
        selection_settings = host.model_settings(
            actor,
            a,
            host.uuid.uuid4().hex,
            task=identity,
            purpose="skill_selection",
            has_images=any(f["kind"] == "image" for f in files),
            has_video=any(f["kind"] == "video" for f in files),
            has_audio=any(f["kind"] == "audio" for f in files),
        )
        try:
            judgment = host.conversation_judgment.choose(
                selection_settings,
                text,
                [] if explicit_research else routing_history,
                previous=previous_plan,
                observe_title=(
                    suggested_titles.append
                    if meta.get("title_source") == "excerpt"
                    else None
                ),
                observe_reaction=suggested_reactions.append,
                client_surface=client_surface,
                goals=current_goals,
                ideas=current_ideas,
                capabilities=current_capabilities,
                routing_only=True,
                connector_draft=draft[1] if draft else None,
                source_context=host.attachments.context(files),
                source_files=files,
            )
        finally:
            selection_settings.clear()
        if host.run_cancelled(actor, identity):
            raise RuntimeError("STOPPED")
    from guduu_personal.catalog import capability_availability

    judgment = capability_availability.constrain(judgment, current_capabilities)
    if explicit_research:
        # A missing routing signal must not turn a request for original
        # evidence back into a private, general-knowledge answer.
        if not judgment:
            raise host.public_source_discovery.InsufficientEvidence()
        if (
            "public_sources_only" not in judgment
            and judgment.get("web_search")
            and not judgment.get("history_queries")
        ):
            judgment = {**judgment, "public_sources_only": True}
        if (
            judgment.get("intent") == "reply"
            and not judgment.get("public_sources_only")
            and host.public_source_discovery.standalone(
                {**judgment, "public_sources_only": True}, text
            )
            and not judgment.get("history_queries")
        ):
            raise host.public_source_discovery.InsufficientEvidence()
    if explicit_goal:
        if not judgment:
            judgment = host.conversation_judgment.unavailable()
        if not judgment.get("unavailable_capabilities"):
            judgment = {
                **judgment,
                "intent": "reply",
                "needs_planning": True,
                "connection": "none",
                "read_services": [],
                "web_search": False,
                "public_sources_only": False,
                "email_compose": False,
            }
    public_only = host.public_source_discovery.standalone(judgment, text) and not (
        files
        or selected_skill
        or github_target
        or output_format
        or report_kind
        or continuation
        or previous_plan
    )
    if public_only:
        # Use the paired page tools, not provider-native search or Matrix task routing.
        judgment = {
            **judgment,
            "intent": "reply",
            "web_search": False,
            "history_queries": [],
        }
    review_first = (
        judgment
        and judgment.get("intent") in ("reply", "task_execution", "task_channel")
        and not judgment.get("unavailable_capabilities")
        and host.goal_planning.requests_connector_plan(text)
    )
    preview_reads = review_first and not (
        files or output_format or github_target or report_kind
    )
    accept_draft = bool(
        draft
        and judgment
        and not judgment.get("unavailable_capabilities")
        and (
            restore
            or judgment.get("accept_connector_draft")
            or text.strip().casefold().rstrip(".。")
            in (
                "create this goal",
                "create the goal from the draft above now",
                "建立這個目標",
                "\u521b建\u8fd9\u4e2a目\u6807", "創建這個目標",
                "この目標を作成",
                "이 목표 만들기",
            )
        )
    )
    if review_first or accept_draft or restore:
        judgment = {
            **judgment,
            "intent": "reply",
            "needs_planning": True,
            "connection": "none",
            "read_services": [],
            "email_compose": False,
            "web_search": False,
        }
    if (
        not (accept_draft or restore or review_first)
        and judgment
        and not judgment.get("unavailable_capabilities")
        and judgment.get("intent") == "reply"
        and not (files or output_format or cooperation_mode or github_target)
    ):
        judgment = {
            **judgment,
            "connection": host.connection_tasks.inbox_request(text, judgment),
        }
    if doc.get("main_ai_tools") and not (public_only or review_first or accept_draft or restore):
        from guduu_personal.execution import main_ai_tools

        judgment = main_ai_tools.release(judgment)
    # Route is durable before planner admission; a budget pause cannot replay it.
    doc["conversation_judgment"] = judgment
    with host.database() as c:
        c.execute(
            "UPDATE turns SET document=? WHERE actor=? AND id=?",
            (host.seal(actor, identity, doc), actor, identity),
        )
    requested_reads = host.connector_tools.requested(judgment)
    if len(requested_reads) == 1 and not (
        files or output_format or cooperation_mode or github_target
    ):
        doc["connection_task_id"] = host.connection_tasks.prepare(
            host, actor, thread, identity, text, requested_reads[0]
        )
        with host.database() as c:
            c.execute(
                "UPDATE turns SET document=? WHERE actor=? AND id=?",
                (host.seal(actor, identity, doc), actor, identity),
            )
        doc["connection_task_result"] = host.connection_tasks.execute(
            host, actor, doc["connection_task_id"], thread, identity
        )
    if (
        judgment
        and judgment.get("needs_planning")
        and not doc.get("connection_task_id")
    ):
        if accept_draft:
            doc["connector_draft_source"] = draft[0]
            judgment = {
                k: v
                for k, v in judgment.items()
                if k not in host.goal_planning.GOAL_FIELDS
            }
            planned = {
                "goal": {
                    **draft[1],
                    "action": "replan" if restore else "create",
                    "evidence": text[:1000],
                }
            }
        elif restore:
            planned = None
            doc["connector_plan_preview"] = True
            judgment = {
                k: v
                for k, v in judgment.items()
                if k not in host.goal_planning.GOAL_FIELDS
            }
        elif resuming and "goal_planning" in resume_doc:
            planned = resume_doc["goal_planning"]
        else:
            planner_settings = host.model_settings(
                actor,
                a,
                host.uuid.uuid4().hex,
                task=identity,
                purpose="skill_selection",
                has_images=any(f["kind"] == "image" for f in files),
                has_video=any(f["kind"] == "video" for f in files),
                has_audio=any(f["kind"] == "audio" for f in files),
            )
            try:
                planned = host.goal_planning.plan(
                    planner_settings,
                    text,
                    routing_history,
                    current_goals,
                    current_ideas,
                    source_context=host.attachments.context(files),
                    source_files=files,
                )
            finally:
                planner_settings.clear()
        if preview_reads and not accept_draft:
            planned = host.goal_planning.preview(planned, text)
            judgment = {
                k: v
                for k, v in judgment.items()
                if k not in host.goal_planning.GOAL_FIELDS
            }
            doc["connector_plan_preview"] = True
        doc["goal_planning"] = planned
        if planned:
            if not accept_draft:
                planned = {
                    **planned,
                    "goal": host.goal_turn_receipts.target_idea(
                        planned.get("goal"), current_ideas
                    ),
                }
            judgment = {**judgment, **planned}
        doc["conversation_judgment"] = judgment
        with host.database() as c:
            c.execute(
                "UPDATE turns SET document=? WHERE actor=? AND id=?",
                (host.seal(actor, identity, doc), actor, identity),
            )
    with host.database() as c:
        doc["goal_execution_bound"] = host.goal_execution.bind(
            host,
            c,
            actor,
            thread,
            identity,
            text,
            (judgment or {}).get("goal_execution"),
            output_format,
        )
    if suggested_reactions:
        doc["message_reaction"] = {"emoji": suggested_reactions[0], "source": "model"}
    if (
        host.task_budget.enabled()
        and judgment
        and judgment["intent"] not in ("task_execution", "task_channel")
    ):
        from guduu_personal.billing import budget_scopes

        budget_scopes.release_guard(host, actor, identity)
    return judgment, public_only
