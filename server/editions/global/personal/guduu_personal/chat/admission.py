# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Prepare a send under the caller-owned account transaction before generation."""
from guduu_personal.execution import execution_trace as _trace


@_trace.timed("admission")
def prepare(host, c, actor, a, body, action, resuming, resume_doc):
    retry = None
    retry_source = None
    retry_files = []
    if resuming and resume_doc.get("file_retry"):
        retry = resume_doc["file_retry"]
        source = c.execute(
            "SELECT * FROM turns WHERE actor=? AND thread=? AND id=?",
            (actor, a["thread"], retry["turn"]),
        ).fetchone()
        if not source or source["status"] != "succeeded":
            raise host.Rejected("FILE_RETRY_UNAVAILABLE", 409)
        retry_source = host.unseal(actor, source["id"], source["document"])
        entry = host.file_bundle.selected(retry_source, retry)
        if entry.get("retry_turn") != body["id"]:
            raise host.Rejected("FILE_RETRY_UNAVAILABLE", 409)
        original = resume_doc["retry_original"]
        target = resume_doc["retry_target"]
    if action == "file_retry":
        if (
            set(body)
            != {"action", "revision", "thread", "id", "turn", "file_index", "consent"}
            or body["consent"] is not True
            or type(body["turn"]) != str
            or body["thread"] != a["thread"]
        ):
            raise host.Rejected("INVALID_REQUEST")
        source = c.execute(
            "SELECT * FROM turns WHERE actor=? AND thread=? AND id=?",
            (actor, a["thread"], body["turn"]),
        ).fetchone()
        if not source or source["status"] != "succeeded":
            raise host.Rejected("FILE_RETRY_UNAVAILABLE", 409)
        retry_source = host.unseal(actor, source["id"], source["document"])
        host.snapshot(c, actor)  # Expire abandoned attempts before checking their source.
        host.file_bundle.refresh_retries(host, c, actor, a["thread"], retry_source)
        entry = host.file_bundle.selected(retry_source, body)
        if (
            entry.get("state") != "failed"
            or entry.get("retry_turn")
            or entry.get("format") not in ("docx", "xlsx", "pptx")
        ):
            raise host.Rejected("FILE_RETRY_UNAVAILABLE", 409)
        retry = {"turn": source["id"], "file_index": body["file_index"]}
        for f in retry_source.get("attachments", []):
            row = c.execute(
                "SELECT document FROM attachments WHERE actor=? AND thread=? AND id=?",
                (actor, a["thread"], f["id"]),
            ).fetchone()
            if not row:
                raise host.Rejected("ATTACHMENT_CHANGED", 409)
            retry_files.append(host.unseal(actor, "attachment:" + f["id"], row["document"]))
        original = retry_source.get("retry_original", retry_source["text"])
        target = retry_source.get("retry_target", body["file_index"] + 1)
        body = dict(
            body,
            action="send",
            text=(
                "只重新產生原任務第 "
                + str(target)
                + " 份 "
                + entry["format"].upper()
                + " 檔案。其他成功檔案不可重新產生。原任務："
                + original
            ),
        )
        body.pop("turn")
        body.pop("file_index")
        action = "send"
    continuation = body.pop("continuation_of", None)
    if continuation is not None:
        if (
            action != "send"
            or retry
            or type(continuation) != str
            or not host.re.fullmatch("[a-f0-9]{32}", continuation)
        ):
            raise host.Rejected("INVALID_REQUEST")
        source = c.execute(
            "SELECT status FROM turns WHERE actor=? AND thread=? AND id=?",
            (actor, a["thread"], continuation),
        ).fetchone()
        if not source or source["status"] != "stopped":
            raise host.Rejected("NOT_READY", 409)
    conversation_send = body.pop("send_scope", None)
    send_proof = body.pop("send_proof", None) if conversation_send else None
    if conversation_send is not None and (
        action != "send"
        or conversation_send not in ("current_conversation", "private_context")
    ):
        raise host.Rejected("INVALID_REQUEST")
    capture_replay = body.pop("record_replay", False)
    if type(capture_replay) is not bool:
        raise host.Rejected("INVALID_REQUEST")
    raw_surface = body.pop("client_surface", None) if action == "send" else None
    try:
        client_surface = host.native_capabilities.clean(raw_surface)
    except ValueError:
        raise host.Rejected("INVALID_CLIENT_SURFACE")
    if (
        action != "send"
        or set(body)
        not in (
            {"action", "revision", "thread", "id", "text", "consent"},
            {"action", "revision", "thread", "id", "text", "consent", "attachments"},
        )
        or body["consent"] is not True
    ):
        raise host.Rejected("INVALID_REQUEST")
    if (
        type(body["id"]) != str
        or not host.re.fullmatch("[a-f0-9]{32}", body["id"])
        or type(body["text"]) != str
        or not body["text"].strip()
        or len(body["text"]) > (4200 if retry else 4000)
    ):
        raise host.Rejected("INVALID_REQUEST")
    if body["thread"] != a["thread"]:
        raise host.Rejected("CHANGED", 409)
    send_approval = None
    current = host.snapshot(c, actor)
    text = body["text"].strip()
    identity = body["id"]
    if not current["compatible"] or (len(current["turns"]) >= 40 and not resuming):
        raise host.Rejected("NOT_READY", 409)
    files = (
        host.attachments.resumed(
            host,
            c,
            actor,
            a["thread"],
            retry["turn"] if retry else identity,
            resume_doc.get("attachments", []),
        )
        if resuming
        else (
            retry_files
            if retry
            else host.attachments.selected(
                host, c, actor, a["thread"], body.get("attachments", [])
            )
        )
    )
    private_send = conversation_send == "private_context" and not (
        resuming or retry or continuation or capture_replay
    )
    selected_files = list(files)
    if conversation_send and host.privacy_pairing.required():
        send_approval = host.privacy_pairing.verify_review(
            host,
            c,
            actor,
            {**body, "device_proof": send_proof},
            conversation_send=True,
            selected_files=selected_files if private_send else None,
        )
    if any(f.get("privacy_av") for f in files) and not host.privacy_tasks.enabled():
        raise host.Rejected("LOCAL_PRIVACY_GATEWAY_UNAVAILABLE", 409)
    reviewed_files = [f for f in files if f.get("privacy_av")] if private_send else files
    if host.privacy_tasks.enabled() and any(
        f.get("kind") in ("video", "audio") for f in reviewed_files
    ):
        from guduu_personal.privacy import privacy_av_review

        try:
            privacy_av_review.check_files(host, c, actor, reviewed_files)
        except RuntimeError:
            raise host.Rejected("LOCAL_PRIVACY_MEDIA_UNSUPPORTED", 409) from None
    report_kind = host.capability_reports.requested(text)
    if not files and not report_kind and not retry and not resuming:
        files = host.generated_files.named_revision_source(
            host, c, actor, a["thread"], text, current["turns"]
        )
    from guduu_personal.execution.evidence_guard import local_only
    if local_only(files):
        raise host.Rejected("LOCAL_PRIVACY_REVIEW_REQUIRED", 409)
    if getattr(host, "offline_goal_connector", None) is not None:
        from guduu_personal.goals import chat_execution
        if files or retry or resuming or continuation or conversation_send or capture_replay:
            raise host.Rejected("INVALID_REQUEST")
        return chat_execution.send(host, c, actor, a, identity, text), None
    try:
        edit_format = None if report_kind else host.generated_files.edit_format(files)
    except ValueError:
        raise host.Rejected("FILE_EDIT_ONLY")
    try:
        output_format = (
            None
            if report_kind
            else (
                ("bundle:" + entry["format"])
                if retry
                else edit_format
                or host.generated_files.requested(text)
                or host.image_generation.requested(text, files)
            )
        )
    except ValueError as exc:
        raise host.Rejected(
            str(exc)
            if str(exc) in ("FILE_BUNDLE_LIMIT", "FILE_BUNDLE_FORMAT")
            else "INVALID_REQUEST"
        )
    previous_plan = host.cooperation.latest(current["turns"])
    cooperation_mode = not (report_kind or files or retry) and host.cooperation.requested(
        text, previous_plan, host.cooperation.discussion(current["turns"])
    )
    if cooperation_mode:
        output_format = None  # A recurring request must not run a one-off file/image job.
    segmented = host.file_segments.requested(text, output_format, files)
    image_output = output_format in ("png", "jpg")
    github_target = (
        None
        if (files and not report_kind) or output_format or cooperation_mode
        else host.github_connection.target(
            ("讀取 " + text) if report_kind and "https://github.com/" in text else text, a
        )
    )
    if (
        github_target
        and host.os.environ.get("PERSONAL_CLOUD_CODING") == "1"
        and any(
            w.get("repository") == "/".join(github_target)
            for w in a.get("coding_workspaces", [])
        )
    ):
        github_target = (
            None  # Connected projects use semantic task routing and real execution.
        )
    if host.free_allowance.is_free(host.ROOT, actor) and (
        files or retry or report_kind or output_format or segmented or github_target
    ):
        raise host.Rejected("MODEL_FREE_UPGRADE_REQUIRED", 409)
    selected_skill, skill_reply = host.skills.selection(a, text)
    if not report_kind and (files or output_format or cooperation_mode):
        selected_skill, skill_reply = None, None
    if (
        not cooperation_mode
        and not files
        and not output_format
        and host.skills.save_command(text)
    ):
        previous = next(
            (
                t
                for t in reversed(current["turns"])
                if t["status"] == "succeeded" and t["reply"]
            ),
            None,
        )
        if previous:
            host.skills.draft(a, previous)
            host.save(c, actor, a)
            skill_reply = "已建立技能草稿，尚未啟用。請到設定 → 能力與連接 → 技能，檢查名稱與步驟後儲存。"
        else:
            skill_reply = "請先完成一次對話，再將方法存為技能。"
    if skill_reply and not resuming:
        doc = {
            "continuation_of": continuation,
            "text": text,
            "reply": skill_reply,
            "model": "GuDuu",
            "provider": a["source"],
            "skills_revision": a.get("skills_revision", 0),
        }
        c.execute(
            "INSERT INTO turns VALUES (?,?,?,?,?,?)",
            (
                actor,
                identity,
                a["thread"],
                "succeeded",
                host.time.time(),
                host.seal(actor, identity, doc),
            ),
        )
        return host.jsonify(host.snapshot(c, actor)), None
    natural = host.natural_memory.enabled(actor, host.KEY, host.SERVER, a)
    command = (
        None
        if report_kind
        or cooperation_mode
        or natural
        or github_target
        or files
        or output_format
        else host.memory.command(
            text, a, identity, limit=host.personal_memory_capacity(actor, a)
        )
    )
    if command is not None and not resuming:
        receipts = {
            "saved": "已儲存個人記憶，之後會按問題檢索使用。",
            "deleted": "已刪除這條個人記憶，後續請求不再載入它，既有聊天記錄仍保留。",
            "not_found": "沒有找到完全相同的記憶。請到設定中的個人記憶選擇要修改或刪除的項目。",
            "MEMORY_DUPLICATE": "已有相同記憶，沒有重複新增。",
            "MEMORY_CONFLICT": "可能與已有記憶重複或衝突。尚未儲存，請在個人記憶設定中選擇替換或保留兩者。",
            "MEMORY_LIMIT": "記憶已達 20 條，請先整理已有記憶。",
        }
        reply = receipts.get(
            command, "沒有變更記憶。請在個人記憶設定中檢查內容與到期時間。"
        )
        host.save(c, actor, a)
        c.execute(
            "UPDATE turns SET status='discarded' WHERE actor=? AND status='pending'",
            (actor,),
        )
        doc = {
            "continuation_of": continuation,
            "text": text,
            "reply": reply,
            "model": "GuDuu",
            "provider": a["source"],
            "memory_revision": a.get("memory_revision", 0),
            "memory_refs": [],
            "memory_command": True,
        }
        c.execute(
            "INSERT INTO turns VALUES (?,?,?,?,?,?)",
            (
                actor,
                identity,
                a["thread"],
                "succeeded",
                host.time.time(),
                host.seal(actor, identity, doc),
            ),
        )
        meta = host.thread_meta(c, actor, a["thread"])
        if not meta["title"]:
            meta.update(title=text[:48], title_source="excerpt")
        c.execute(
            "UPDATE conversations SET updated=?,document=? WHERE actor=? AND id=?",
            (
                host.time.time(),
                host.seal(actor, "thread:" + a["thread"], meta),
                actor,
                a["thread"],
            ),
        )
        return host.jsonify(host.snapshot(c, actor)), None
    if not current["can_send"] and not resuming:
        raise host.Rejected("NOT_READY", 409)
    if getattr(host, "resident_chat_actor", None) == actor or getattr(host, "read_executor", None) is not None:
        from guduu_personal.goals import chat_execution
        if chat_execution.resident(host, actor) and chat_execution.accepts(text):
            # Main AI judges every message. Words alone never open an executor task for managed
            # accounts; this adapter only takes commands for a task it already has in this thread.
            extras = files or retry or resuming or continuation or capture_replay
            if not extras and (
                chat_execution.controls(c, actor, a["thread"], text)
                or not (private_send or chat_execution.managed(host))
            ):
                return chat_execution.send(host, c, actor, a, identity, text), None
    goal_file_candidate = output_format in (
        "txt",
        "md",
        "csv",
        "json",
        "docx",
        "xlsx",
        "pptx",
        "pdf",
    ) and any(
        g["status"] == "active" and any(not step["completed"] for step in g["steps"])
        for g in host.goal_followup.context(host, c, actor, a["thread"])
    )
    judge_turn = not (
        report_kind
        or retry
        or selected_skill
        or (output_format and not goal_file_candidate)
    )
    explicit_goal = (
        judge_turn
        and not (
            files
            or selected_skill
            or github_target
            or output_format
            or report_kind
            or continuation
            or cooperation_mode
        )
        and host.main_chat_send.requires_goal_workflow(text)
    )
    if explicit_goal:
        # With tools Main AI decides from the whole message; only plan approval keeps a fixed route.
        from guduu_personal.execution import main_ai_tools

        explicit_goal = main_ai_tools.reviewed_plan_only(host, actor, text)
    explicit_research = (
        judge_turn
        and not (
            files
            or selected_skill
            or github_target
            or output_format
            or report_kind
            or continuation
            or previous_plan
            or cooperation_mode
        )
        and host.public_source_discovery.requests_public_originals(text)
    )
    visible_turns = [
        t
        for t in current["turns"]
        if t["status"] == "succeeded"
        and host.history_continuity.recallable(t)
        and host.personal_identity.usable_history(t, a.get("name", "GuDuu"))
        and not t.get("github_source")
        and t.get("skill_id") == (selected_skill["id"] if selected_skill else None)
        and t.get("skills_revision", 0) == a.get("skills_revision", 0)
        and t.get("rules_revision", 0) == a.get("rules_revision", 0)
        and host.history_continuity.compatible(t, a, a["thread"], natural)
    ]
    history = host.history_compaction.compact_history(visible_turns)
    routing_history = []
    for prior in current["turns"][-12:]:
        if prior["status"] not in (
            "succeeded",
            "uncertain",
        ) or not host.history_continuity.recallable(prior):
            continue
        if (
            not host.history_continuity.compatible(prior, a, a["thread"], natural)
            or prior.get("rules_revision", 0) != a.get("rules_revision", 0)
            or prior.get("skills_revision", 0) != a.get("skills_revision", 0)
        ):
            continue
        routing_history.append({"role": "user", "content": prior["text"]})
        if prior.get("task_route"):
            routing_history.append(
                {
                    "role": "assistant",
                    "content": host.json.dumps(prior["task_route"], ensure_ascii=False),
                }
            )
        elif prior.get("reply"):
            routing_history.append(host.attachment_history.messages(prior)[1])
    if not a["thread"]:
        a["thread"] = host.uuid.uuid4().hex
    today = host.time.strftime("%Y-%m-%d", host.time.gmtime())
    a["count"] = (a["count"] if a["day"] == today else 0) + (0 if resuming else 1)
    a["day"] = today
    # Keep legacy counters for compatibility; weekly admission occurs at each model dispatch.
    host.save(c, actor, a)
    thread = a["thread"]
    run_binding = host.binding(a)
    meta = host.thread_meta(c, actor, thread)
    if not meta["title"]:
        meta.update(title=text[:48], title_source="excerpt")
    c.execute(
        "UPDATE conversations SET updated=?,document=? WHERE actor=? AND id=?",
        (host.time.time(), host.seal(actor, "thread:" + thread, meta), actor, thread),
    )
    memories = []
    if not natural and not explicit_research and not explicit_goal:
        memories = host.memory_views.with_cited_sources(
            a, host.memory.retrieve(a, text), text, current["turns"], natural=False
        )
        host.memory_views.attach_origins(c, actor, a, memories, natural=False)
    doc = {
        "continuation_of": continuation,
        "assistant_name": a.get("name", "GuDuu"),
        "skill_id": selected_skill["id"] if selected_skill else None,
        "skills_revision": a.get("skills_revision", 0),
        "rules_revision": a.get("rules_revision", 0),
        "memory_revision": a.get("memory_revision", 0),
        "memory_refs": [{"id": v["id"], "version": v["version"]} for v in memories],
        "text": text,
        "model": ("GuDuu AI" if a["source"] == "platform" else a["model"]),
        "provider": a["source"],
    }
    if capture_replay:
        doc["replay_authority"] = host.task_budget.account_fingerprint(a)
        doc["replay_history_epoch"] = host.execution_replay.history_epoch(c, actor)
    if report_kind or files or retry:
        history = []
    if report_kind or files or output_format:
        memories = []
    if output_format:
        doc["skill_receipt"] = "檔案生成 · " + (
            "多檔交付" if output_format.startswith("bundle:") else output_format.upper()
        )
    if retry:
        doc.update(file_retry=retry, retry_original=original, retry_target=target)
    if segmented:
        doc["generation_progress"] = {
            "phase": "planning",
            "completed": 0,
            "total": 0,
            "updated": host.time.time(),
        }
    if send_approval:
        doc["goal_source_device"] = send_approval
    doc["attachments"] = [host.attachments.metadata(f) for f in files]
    # Idempotent retries compare against what the client asked for, not
    # files attached automatically (for example named revision sources).
    doc["requested_attachments"] = list(body.get("attachments", []))
    if host.task_budget.enabled() or host.privacy_tasks.enabled():
        doc["budget_request"] = (
            {**body, "continuation_of": continuation} if continuation else dict(body)
        )
        if raw_surface is not None:
            doc["budget_request"]["client_surface"] = raw_surface
        if capture_replay:
            doc["budget_request"]["record_replay"] = True
    settings = (
        host.image_generation.prepare(host, actor, identity, files, text)
        if image_output
        else host.model_settings(
            actor,
            a,
            identity,
            task=identity,
            purpose="dialogue",
            private_dialogue=True,
            text="" if judge_turn else text,
            has_images=any(f["kind"] == "image" for f in files),
            has_video=any(f["kind"] == "video" for f in files),
            has_audio=any(f["kind"] == "audio" for f in files),
        )
    )
    if image_output:
        doc.update(model=settings["model"], provider="platform")
    if any(f["kind"] in ("video", "audio") for f in files):
        from attachment_protocol import video_model

        actual = settings.get("_selection", {}).get("actual_model", settings["model"])
        if any(f["kind"] == "video" for f in files) and not video_model(actual):
            raise host.Rejected("ATTACHMENT_MODEL")
        if any(f["kind"] == "audio" for f in files):
            from guduu_personal.privacy import privacy_av_transport

            if not privacy_av_transport.audio_model(actual):
                raise host.Rejected("ATTACHMENT_MODEL")
    if any(f["kind"] == "image" for f in files):
        from attachment_protocol import vision_model

        if not vision_model(
            settings.get("_selection", {}).get("actual_model", settings["model"])
        ):
            raise host.Rejected("ATTACHMENT_MODEL")
    for f in [] if retry or resuming else files:
        c.execute(
            "UPDATE attachments SET turn_id=? WHERE actor=? AND thread=? AND id=?",
            (identity, actor, a["thread"], f["id"]),
        )
    if "_selection" in settings:
        doc.update(
            model=settings["_selection"]["actual_model"],
            model_selection=settings["_selection"],
        )
    if retry:
        entry["retry_turn"] = identity
        c.execute(
            "UPDATE turns SET document=? WHERE actor=? AND id=?",
            (host.seal(actor, retry["turn"], retry_source), actor, retry["turn"]),
        )
    if resuming:
        doc = {**resume_doc, **doc}
        c.execute(
            "UPDATE turns SET status='pending',created=?,document=? WHERE actor=? AND id=?",
            (
                host.time.time(),
                host.seal(actor, identity, doc),
                actor,
                identity,
            ),
        )
    else:
        c.execute(
            "INSERT INTO turns VALUES (?,?,?,?,?,?)",
            (
                actor,
                identity,
                thread,
                "pending",
                host.time.time(),
                host.seal(actor, identity, doc),
            ),
        )
    if host.task_budget.enabled() and not resuming:
        from guduu_personal.billing import budget_scopes

        budget_scopes.prepare_private(
            host,
            c,
            actor,
            thread,
            identity,
            parent=retry["turn"] if retry else continuation,
            files=files,
            routing=judge_turn,
        )
        bound = (
            len(host.json.dumps(history, ensure_ascii=False).encode())
            + len(text.encode())
            + 8192
            + sum(
                max(
                    f.get("characters", 0),
                    (
                        80000
                        if f.get("kind") in ("video", "audio")
                        else 12000 if f.get("kind") == "image" else 0
                    ),
                )
                for f in files
            )
        )
        try:
            quote = (
                None
                if judge_turn or host.free_allowance.isolated_source(host.ROOT, actor)
                else host.free_allowance.ledger(host.ROOT, actor).prepare_task(
                    actor,
                    identity,
                    settings.get("_selection", {}).get("actual_model", settings["model"]),
                    bound,
                    8192 if image_output else settings.get("_free_output_limit", 2048),
                )
            )
        except host.model_access.UsageError as exc:
            raise host.Rejected(str(exc), 409) from None
        if quote:
            doc["budget_revision"] = a["revision"]
            doc["budget_context"] = host.task_budget.account_fingerprint(a)
            c.execute(
                "UPDATE turns SET status='budget_paused',document=? WHERE actor=? AND id=?",
                (host.seal(actor, identity, doc), actor, identity),
            )
            settings.clear()
            return host.jsonify(host.snapshot(c, actor)), None
    return None, (
        body,
        capture_replay,
        client_surface,
        continuation,
        conversation_send,
        cooperation_mode,
        current,
        doc,
        explicit_goal,
        explicit_research,
        files,
        github_target,
        history,
        identity,
        image_output,
        judge_turn,
        memories,
        meta,
        natural,
        output_format,
        previous_plan,
        private_send,
        report_kind,
        retry,
        routing_history,
        run_binding,
        segmented,
        selected_files,
        selected_skill,
        send_approval,
        settings,
        text,
        thread,
        visible_turns,
    )
