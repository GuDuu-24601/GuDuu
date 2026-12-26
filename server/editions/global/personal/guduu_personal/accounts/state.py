# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Account projections bound to live service hooks and the existing transaction."""

import time
from guduu_personal.search import cloud_browser_live
from guduu_personal.execution import evidence_guard
from guduu_personal.chat import contract
from guduu_personal.accounts import federation_state


def bind_snapshot(host):
    def snapshot(c, actor):
        a = host.account(c, actor)
        items = []
        version_documents = {}
        replay_states = host.execution_replay.statuses(c, actor)
        if host.daily_claims.enabled(host.ROOT):
            host.daily_claims.initialize(host.ROOT, actor, 100 if a.get("free_registration_gift") else 0)
        elif host.free_allowance.enabled():
            host.free_allowance.wallet(host.ROOT, actor).initialize(
                actor, 100 if a.get("free_registration_gift") else 0
            )
        host.expire_pending(c, actor)
        active = c.execute(
            "SELECT id,thread FROM turns WHERE actor=? AND status='pending' ORDER BY created", (actor,)
        ).fetchall()
        for row in c.execute(
            "SELECT * FROM turns WHERE actor=? AND thread=? ORDER BY created,id LIMIT 41",
            (actor, a["thread"]),
        ):
            doc = host.unseal(actor, row["id"], row["document"])
            if doc.get("cooperation", {}).get("kind") == "task_channel":
                doc["cooperation"]["operation_expires"] = (
                    doc["cooperation"].get("updated", row["created"]) + 86400
                )
            version_documents[row["id"]] = doc
            host.file_bundle.refresh_retries(host, c, actor, a["thread"], doc)
            connection_task = (
                host.connection_tasks.for_turn(host, c, actor, row["thread"], row["id"], doc)
                if row["status"] in ("pending", "succeeded", "uncertain")
                else None
            )
            paused = host.task_budget.enabled() and row["status"] == "budget_paused"
            quote = host.stripe_billing.store(host.ROOT).quote(actor, row["id"]) if paused else None
            # A saved summary is historical and must not revive authorization controls.
            show_cards = not doc.get("connection_task_id") or (
                connection_task is not None and not doc.get("saved_connector_summary")
            )
            items.append(
                {
                    "context_recovery": host.context_recovery.available(
                        host, c, actor, a, row, doc
                    ),
                    "execution_replay": (
                        replay_states.get(row["id"])
                        if all(
                            doc.get(k, 0) == a.get(k, 0)
                            for k in ("memory_revision", "rules_revision", "skills_revision")
                        )
                        else None
                    ),
                    "privacy_review": host.privacy_pairing.review(
                        host,
                        c,
                        actor,
                        a,
                        row["id"],
                        host.privacy_tasks.project(doc, row["status"]),
                    ),
                    "cloud_browser": cloud_browser_live.project(doc, row["status"]),
                    "task_budget": (
                        host.stripe_billing.store(host.ROOT).task_status(actor, row["id"])
                        if host.task_budget.enabled()
                        else None
                    ),
                    "message_reaction": host.conversation_judgment.message_reaction(doc, row["status"]),
                    "task_discussion_closed": (
                        bool(doc.get("task_discussion_closed"))
                        if row["status"] == "succeeded"
                        else False
                    ),
                    "task_discussion": (
                        bool(doc.get("task_discussion")) if row["status"] == "succeeded" else False
                    ),
                    "cooperation": doc.get("cooperation") if row["status"] == "succeeded" else None,
                    "association_receipt": (
                        doc.get("association_receipt") if row["status"] == "succeeded" else None
                    ),
                    "idea_receipt": doc.get("idea_receipt") if row["status"] == "succeeded" else None,
                    "goal_receipt": doc.get("goal_receipt") if row["status"] == "succeeded" else None,
                    "connection_cards": (
                        doc.get("connection_cards", [])
                        if row["status"] == "succeeded" and show_cards
                        else []
                    ),
                    "connection_task": connection_task,
                    "id": row["id"],
                    "text": doc["text"],
                    "reply": doc.get("reply") if row["status"] == "succeeded" else None,
                    "email_draft": doc.get("email_draft") if row["status"] == "succeeded" else None,
                    "partial_reply": host.dialogue_stream.projection(
                        host, c, actor, a, doc, row["status"]
                    ),
                    "native_action_receipt": (
                        doc.get("native_action_receipt") if row["status"] == "succeeded" else None
                    ),
                    "native_action_reply": (
                        doc.get("reply")
                        if row["status"] == "succeeded" and doc.get("native_action_receipt")
                        else None
                    ),
                    "status": row["status"],
                    "allowance_notice": doc.get("allowance_notice", ""),
                    "budget_quote": quote,
                    **({"budget_recovery": evidence_guard.budget_recovery(quote, int(time.time()*1000))}
                       if paused else {}),
                    "model": "GuDuu" if host.task_budget.enabled() else doc["model"],
                    "continuation_of": doc.get("continuation_of"),
                    "prompt_suggestion": (
                        doc.get("prompt_suggestion", "") if row["status"] == "succeeded" else ""
                    ),
                    "memory_receipt": doc.get("memory_receipt", ""),
                    "natural_epoch": doc.get("natural_epoch"),
                    "memory_command": doc.get("memory_command", False),
                    "memory_restriction": doc.get("memory_restriction", False),
                    "memory_revision": doc.get("memory_revision", 0),
                    "rules_revision": doc.get("rules_revision", 0),
                    "skills_revision": doc.get("skills_revision", 0),
                    "skill_id": doc.get("skill_id"),
                    "skill_receipt": doc.get("skill_receipt", ""),
                    "memory_refs": doc.get("memory_refs", []),
                    "github_source": doc.get("github_source"),
                    "web_search": (
                        (doc.get("usage") or {}).get("web_search")
                        if row["status"] == "succeeded"
                        else None
                    ),
                    "attachments": doc.get("attachments", []),
                    "generation_progress": {
                        k: v
                        for k, v in doc.get("generation_progress", {}).items()
                        if k in ("phase", "completed", "total", "file", "part", "parts")
                    },
                    "file_bundle": host.file_bundle.projection(doc, row["status"]),
                    "generated_file": host.generated_files.projection(doc, row["status"]),
                    "exported_pdf": host.office_pdf.projection(doc, row["status"]),
                    "code_delivery": host.draft_pr.projection(doc),
                    "task_phase": doc.get("task_phase"),
                    "task_request": bool(doc.get("task_request")),
                    "task_link": doc.get("task_link"),
                    "task_route": doc.get("task_route"),
                    "failure_notice": doc.get("failure_notice", ""),
                    "failure_detail": {
                        k: v
                        for k, v in (doc.get("failure_detail") or {}).items()
                        if k in ("code", "required_tokens", "remaining_units", "unit")
                    }
                    if doc.get("failure_notice") == "model_reservation_denied"
                    else {},
                    "long_wait": (
                        doc["long_wait"]
                        if row["status"] == "pending" and type(doc.get("long_wait")) is int
                        else 0
                    ),
                    "platform_unavailable": row["status"] == "uncertain"
                    and doc.get("provider") == "platform",
                }
            )
            if row["status"] in ("succeeded", "uncertain") and doc.get("connector_retry_review"):
                # Present the existing device-review UI without changing the stored
                # source status or making the original chat request resumable.
                pending = doc["connector_retry_review"]["card"]
                items[-1].update(
                    status="privacy_paused", connection_task=None,
                    privacy_review=host.privacy_pairing.review(
                        host, c, actor, a, row["id"],
                        {k: v for k, v in pending.items() if k != "checkpoint"},
                    ),
                )
            if row["status"] == "succeeded":
                draft = host.saved_wait_draft.project(doc)
                if draft or doc.get("saved_wait_confirmed"):
                    items[-1].update(
                        saved_wait_draft=draft,
                        reply=(doc["goal_planning"]["goal"]["title"]),
                        native_action_reply=None,
                    )
        # Only the latest card for each task may show live source labels.
        # Older turns retain the reviewed plan and non-sensitive action history.
        projected = set()
        for item in reversed(items):
            saved = version_documents[item["id"]]
            if not saved.get("chat_read") or item["status"] != "succeeded":
                continue
            goal_id = saved["goal_receipt"]
            if goal_id not in projected:
                from guduu_personal.goals import chat_execution, goal_automation
                item["reply"], item["goal_progress"] = chat_execution.project(
                    goal_automation.TransactionHost(host, c), c, actor, a["thread"], saved
                )
                projected.add(goal_id)
        newest = next(
            (
                v["id"]
                for v in reversed(items)
                if v.get("cooperation") or v.get("task_discussion") or v.get("task_discussion_closed")
            ),
            None,
        )
        for v in items:
            if v.get("cooperation"):
                v["cooperation"]["superseded"] = v["id"] != newest
        host.file_versions.decorate(items, version_documents)
        host.file_package.decorate(items, version_documents)
        admission_now = host.time.time()
        admission_day = host.time.strftime("%Y-%m-%d", host.time.gmtime(admission_now))
        count = a["count"] if a["day"] == admission_day else 0
        compatible = host.thread_meta(c, actor, a["thread"])["binding"] == host.binding(a)
        ready = (
            a["enabled"]
            and compatible
            and (
                (not host.node_mode.SELF_HOSTED and host.PLATFORM_PATH.is_file())
                if a["source"] == "platform"
                else bool(a["key"] and a["model"])
                and (
                    not host.node_mode.SELF_HOSTED
                    or a.get("provider_endpoint") == host.provider_endpoint(a.get("provider"))
                )
            )
        )
        main_row = c.execute(
            "SELECT id FROM conversations WHERE actor=? ORDER BY created,id LIMIT 1", (actor,)
        ).fetchone()
        main_thread = main_row["id"] if main_row else a["thread"]
        threads = []
        for row in c.execute(
            "SELECT * FROM conversations WHERE actor=? ORDER BY CASE WHEN id=? THEN 0 ELSE 1 END,updated DESC,id LIMIT 200",
            (actor, main_thread),
        ):
            doc = host.unseal(actor, "thread:" + row["id"], row["document"])
            threads.append(
                {
                    "id": row["id"],
                    "title": doc["title"],
                    "created": row["created"],
                    "updated": row["updated"],
                    "source": doc["source"],
                    "model": "GuDuu" if host.task_budget.enabled() else doc["model"],
                    "compatible": doc["binding"] == host.binding(a),
                    "running": any(v["thread"] == row["id"] for v in active),
                }
            )
        natural = host.natural_memory.enabled(actor, host.KEY, host.SERVER, a)
        for item in items:
            sources = version_documents[item["id"]].get("private_memory_sources")
            if sources and item["status"] == "succeeded":
                item["private_memory_sources"] = host.private_chat_context.available_sources(
                    host, c, actor, a, sources, natural
                )
        configured_ready = bool(ready)
        memory_limited = False
        natural_state = host.natural_memory.state(a) if natural else None
        if natural:
            analysis_count = (
                natural_state.get("analysis_count", 0)
                if natural_state.get("analysis_day") == admission_day
                else 0
            )
            count += analysis_count
            memory_limited = analysis_count >= 20
            ready = ready and not memory_limited
            wanted = {ref["id"] for turn in items for ref in turn.get("memory_refs", [])}
            projected = [v for v in host.memory_views.live_facts(natural_state) if v["id"] in wanted][-20:]
            personal_memories = [
                dict(
                    id=v["id"],
                    content=v["content"],
                    enabled=True,
                    source="chat",
                    version=1,
                    created=v["created"],
                    updated=v["created"],
                )
                for v in projected
            ]
        else:
            personal_memories = a.get("memories", [])
        personal_memories = host.memory_views.attach_origins(
            c, actor, a, [dict(v) for v in personal_memories], natural=natural
        )
        overview = None
        if not natural:
            overview = host.memory_views.profile_overview(personal_memories)
            last_check = c.execute(
                "SELECT checked FROM personal_memory_check WHERE actor=?", (actor,)
            ).fetchone()
            overview["checked_at"] = last_check[0] if last_check else None
        weekly = None
        if host.WEEKLY_USAGE:
            if host.task_budget.enabled() or host.free_allowance.isolated_source(host.ROOT, actor):
                try:
                    weekly = host.model_access.journal(host.ROOT, actor, "general").read("personal", actor)
                except host.model_access.UsageError:
                    pass
            else:
                weekly = host.usage_journal(a["source"]).read("personal", actor)
        from guduu_personal.accounts import ai_data_notice

        controls = host.model_access.projection(host.ROOT, actor, a, weekly)
        daily_limit_applies = True
        allowed = weekly["remaining_units"] > 0 if weekly is not None else count < 50
        if host.task_budget.enabled() and weekly is None:
            allowed = False
        if (
            not host.task_budget.enabled()
            and controls
            and a.get("selection") == "manual"
            and a.get("selected_model_pool") in ("opus", "fable")
        ):
            selected_pool = next(p for p in controls["pools"] if p["id"] == a["selected_model_pool"])
            daily_limit_applies = False
            allowed = bool(selected_pool["available"] and selected_pool["usage"]["remaining_units"] > 0)
        if host.stripe_billing.enabled() and controls and controls["pools"]:
            usable = (
                ["general"]
                if host.task_budget.enabled()
                else (
                    [a.get("selected_model_pool", "general")]
                    if a.get("selection") == "manual"
                    else ["general"] + a.get("auto_premium_pools", [])
                )
            )
            # Preserve an independently configured paid pool exemption.
            # Unified accounting alone must not remove the daily limit.
            if not host.task_budget.enabled() or host.stripe_billing.subscriptions_enabled():
                daily_limit_applies = False
            allowed = any(
                p["id"] in usable and p["available"] and p["usage"]["remaining_units"] > 0
                for p in controls["pools"]
            )
        if daily_limit_applies and count >= 50:
            allowed = False
        free_projection = host.free_allowance.projection(host.ROOT, actor)
        if free_projection:
            allowed = (
                allowed and free_projection["service_available"] and free_projection["available"] > 0
            )
        from guduu_personal.execution import send_readiness

        can_send = bool(
            ready
            and allowed
            and len(items) < 40
            and not active
            and not any(v["status"] in ("budget_paused", "privacy_paused") for v in items)
        )
        admission = send_readiness.project(
            can_send=can_send,
            enabled=a["enabled"],
            compatible=compatible,
            configured=configured_ready,
            memory_limited=memory_limited,
            allowed=allowed,
            daily_limited=daily_limit_applies and count >= 50,
            free_service_limited=bool(free_projection and not free_projection["service_available"]),
            active=active,
            turns=items,
            now=admission_now,
        )
        return {
            "chat_contract": contract.project(host, actor, a),
            "goal_heartbeat": host.goal_heartbeat.projection(host, c, actor),
            "goal_reasoning": host.goal_replanning.settings(a),
            "goal_replans": host.goal_replanning.projection(host, c, actor),
            "goal_worker": host.goal_notifications.runtime_status(host, c, actor),
            "history_recall": host.history_recall.settings(a),
            "capability_catalog": host.capability_catalog.project(
                a,
                worker=host.goal_notifications.runtime_status(host, c, actor),
                send_readiness=admission,
            ),
            "goal_automation": host.goal_automation.projection(host, c, actor),
            "goal_delivery_status": host.goal_notifications.projection(c, actor),
            "goal_delivery": host.goal_notifications.settings(host, c, actor),
            "goal_execution_events": host.goal_execution.inbox(host, c, actor),
            "goal_schedule": host.goal_followup.settings(host, c, actor),
            "goal_followups": host.goal_followup.inbox(host, c, actor, a["thread"]),
            "free_allowance": free_projection,
            "membership": host.membership_projection(c, actor) if host.task_budget.enabled() else None,
            "subscription": host.stripe_billing.projection(host.ROOT, actor),
            "model_controls": controls,
            "ai_data_notice": ai_data_notice.projection(a),
            "attachments": host.attachments.drafts(host, c, actor, a["thread"]),
            "weekly_usage": dict(weekly, source=a["source"]) if weekly is not None else None,
            "bot": "personal-main",
            "revision": a["revision"],
            "thread": a["thread"],
            "main_thread": main_thread,
            "threads": threads,
            "compatible": compatible,
            "active_runs": [dict(v) for v in active],
            "profile_templates": (
                host.avatar_profile.catalogue() if host.os.environ.get("PERSONAL_AVATAR_PROFILE") == "1" else []
            ),
            "avatar_identity": host.natural_memory.identity_projection(a, natural),
            "avatar_profile_enabled": host.os.environ.get("PERSONAL_AVATAR_PROFILE") == "1",
            "avatar_profile": (
                host.avatar_profile.projection(a)
                if host.os.environ.get("PERSONAL_AVATAR_PROFILE") == "1"
                else None
            ),
            "mcp": host.mcp_connections.projection(a),
            "connections": host.connection_access.projection(a),
            "github_connection": host.github_connection.projection(a),
            "skill_discovery": host.skill_discovery.projection(a),
            "skills": host.skills.catalog(a),
            "skill_draft": a.get("skill_draft"),
            "skills_revision": a.get("skills_revision", 0),
            "standing_rules": host.personal_rules.items(a),
            "personal_rules": a.get("personal_rules", {"enabled": False, "text": ""}),
            "personalization": host.personalization.snapshot(a),
            "personalization_supported": True,
            "feed_interest_discovery": host.feed_interests.projection(a),
            "personalization_style_version": 2,
            "memory_import": host.memory_import.projection(a) if natural else None,
            **({"memory_overview": overview} if overview is not None else {}),
            "memories": [dict(v, summary=host.memory.summary(v["content"])) for v in personal_memories],
            "memory_revision": a.get("memory_revision", 0),
            "memory_capacity": {
                "limit": host.memory_capacity(actor),
                "used": len(personal_memories)
                + sum(len(v.get("memories", [])) for v in a.get("room_memories", {}).values()),
            },
            "memory_preferences": {
                "enabled": a.get("suggestions_enabled", True),
                "natural_memory": not natural,
                "automatic": not natural,
            },
            "memory_suggestions": [] if natural else a.get("memory_suggestions", []),
            "suggestions_enabled": False if natural else a.get("suggestions_enabled", True),
            "privacy_pairing": host.privacy_pairing.project(host, c, actor),
            "node_mode": host.node_mode.MODE,
            "custom_providers": list(host.PROVIDERS) if host.node_mode.SELF_HOSTED else [],
            "unified_usage": host.task_budget.enabled(),
            "settings": {
                **{k: a[k] for k in ("enabled", "source", "provider", "model")},
                "name": a.get("name", "GuDuu"),
                "avatar": a["avatar_png"],
                "selection": a.get("selection", "auto"),
                "platform_model": a.get("platform_model", ""),
            },
            "has_key": bool(a["key"]),
            "remaining": max(0, 50 - count),
            "turns": items,
            "can_send": can_send,
            "send_readiness": admission,
            "gmail": host.gmail_outbox.connection(a),
            "runtime": {
                "original_replay": True,
                "surface_context": True,
                "surface_context_version": 3,
                "douyin_local_version": 1,
                "terminal_local_version": 1,
                "skins_version": 1,
                "channel_actions_version": 1,
                **federation_state.runtime(),
                "current_conversation_send": host.privacy_tasks.enabled(),
                "private_context_send": host.privacy_tasks.enabled(),
                "room_memory": host.ROOM_MEMORY_SUPPORTED,
                "name": "GuDuu",
                "commit": host.UPSTREAM,
                "tools": bool(host.metering_available(actor, 'tools') and a["source"] == "platform"),
                "tool_access": "owner_snapshot_read_only",
                "tool_call_limit": 4,
                "streaming": bool(
                    host.dialogue_stream.enabled()
                    and host.metering_available(actor, 'tools')
                    and a["source"] == "platform"
                ),
                "memory": not natural,
                "natural_memory": natural,
            },
        }


    return snapshot
