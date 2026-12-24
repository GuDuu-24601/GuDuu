# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Model admission, routing and metering bound to the current service host."""


def shared_balance(host, actor, sandbox_usage):
    """Credits left in the one pool this account spends from; unreadable means none."""
    try:
        journal = (
            host.apple_sandbox_usage.journal(host.ROOT, actor)
            if sandbox_usage
            else host.model_access.journal(host.ROOT, actor, "general")
        )
        return journal.read("personal", actor)["remaining_units"]
    except host.model_access.UsageError:
        return 0


def bind_model_settings(host):
    """Keep host state live, including patched hooks and per-dispatch checks."""

    def model_settings(
        actor,
        account_value,
        request_id,
        *,
        task,
        purpose,
        text="",
        has_images=False,
        has_video=False,
        has_audio=False,
        input_bound=None,
        terminal_model=None,
        terminal_funding=None,
        terminal_catalog_revision=None,
        private_dialogue=False,
        terminal_research=False,
        channel_dialogue=False,
        mail_content=False,
    ):
        from guduu_personal.billing import subscriber_models
        from guduu_personal.connectors import mail_models
        from guduu_personal.privacy import privacy_boundary

        privacy_boundary.bind_actor(actor, host.ROOT)
        if has_audio:
            from guduu_personal.privacy import privacy_av_transport

            if not privacy_av_transport.audio_models():
                raise host.Rejected("ATTACHMENT_MODEL", 409)
        if host.node_mode.SELF_HOSTED:
            if terminal_funding is not None or terminal_model is not None:
                raise host.Rejected("PLATFORM_DISABLED", 409)
            if account_value.get("source") != "custom":
                raise host.Rejected("PROVIDER_CONFIGURATION_REQUIRED", 409)
            endpoint = host.provider_endpoint(account_value.get("provider"))
            if not endpoint or account_value.get("provider_endpoint") != endpoint:
                raise host.Rejected("PROVIDER_CONFIGURATION_CHANGED", 409)
            if not account_value.get("key") or not account_value.get("model"):
                raise host.Rejected("PROVIDER_CONFIGURATION_REQUIRED", 409)
            # The operator's provider bills this credential directly; Cloud pools and
            # entitlements must never be used to authorize or meter this request.
            if has_audio and not privacy_av_transport.audio_model(account_value["model"]):
                raise host.Rejected("ATTACHMENT_MODEL", 409)
            return {
                "endpoint": endpoint,
                "model": account_value["model"],
                "key": account_value["key"],
            }
        from guduu_personal.billing.free_allowance import isolated_source
        funding = isolated_source(host.ROOT, actor)
        sandbox_usage = funding == "sandbox"
        development_gift = funding == "development"
        metered = host.WEEKLY_USAGE or development_gift or sandbox_usage
        if sandbox_usage:
            if terminal_funding is not None or account_value.get("source") != "platform":
                raise host.Rejected("MODEL_FUNDING_MISMATCH", 409)
            try:
                usage = host.apple_sandbox_usage.journal(host.ROOT, actor).read("personal", actor)
                if usage["remaining_units"] <= 0:
                    raise host.model_access.UsageError("MODEL_BUDGET_EXCEEDED")
            except host.model_access.UsageError as exc:
                raise host.Rejected(str(exc), 409) from None
        if development_gift and (terminal_funding is not None or account_value.get("source") != "platform"):
            raise host.Rejected("MODEL_FUNDING_MISMATCH", 409)
        if development_gift and host.WEEKLY_USAGE:
            try:
                gift_journal = host.development_tokens.DevelopmentJournal(host.ROOT, actor)
                if gift_journal.read("personal", actor)["remaining_units"] <= 0:
                    raise host.model_access.UsageError("MODEL_BUDGET_EXCEEDED")
            except host.model_access.UsageError as exc:
                raise host.Rejected(str(exc), 409) from None
        if terminal_funding == "premium":
            from guduu_personal.terminal import terminal_premium

            return terminal_premium.settings(
                host,
                actor,
                account_value,
                request_id,
                task=task,
                purpose=purpose,
                model=terminal_model,
                revision=terminal_catalog_revision,
                search=terminal_research,
            )
        if terminal_model is not None:
            account_value = {
                **account_value,
                "source": "platform",
                "selection": "auto" if terminal_model == "auto" else "manual",
                "platform_model": "" if terminal_model == "auto" else terminal_model,
                "auto_premium_pools": [],
            }
        free = not funding and host.free_allowance.is_free(host.ROOT, actor)
        from guduu_personal.context import context_budget

        # Set on every selection, so a worker thread never keeps another turn's choice.
        context_budget.use_free(free)
        if free:
            if not host.WEEKLY_USAGE:
                raise host.Rejected("MODEL_FREE_UNAVAILABLE", 409)
            if purpose not in host.free_allowance.PURPOSES or has_images or has_video or has_audio:
                raise host.Rejected("MODEL_FREE_UPGRADE_REQUIRED", 409)
            try:
                free_usage = host.free_allowance.ledger(host.ROOT, actor).view(actor, "general")
                if free_usage["remaining_units"] <= 0:
                    raise host.model_access.UsageError("MODEL_FREE_EXHAUSTED")
                if not free_usage["service_available"]:
                    raise host.model_access.UsageError("MODEL_FREE_SERVICE_LIMIT")
            except host.model_access.UsageError as exc:
                raise host.Rejected(str(exc), 409) from None
        source = account_value["source"]
        subscriber = False
        mail_thread = account_value.get("thread", "")
        mail_content = (
            mail_content
            or mail_models.requested()
            or mail_models.marked(host.ROOT, actor, mail_thread)
        )
        if (
            has_audio
            and source == "custom"
            and not privacy_av_transport.audio_model(account_value.get("model"))
        ):
            raise host.Rejected("ATTACHMENT_MODEL", 409)
        if host.node_mode.SELF_HOSTED and source != "custom":
            raise host.Rejected("PROVIDER_CONFIGURATION_REQUIRED", 409)
        if (
            source == "custom"
            and host.node_mode.SELF_HOSTED
            and account_value.get("provider_endpoint")
            != host.provider_endpoint(account_value.get("provider"))
        ):
            raise host.Rejected("PROVIDER_CONFIGURATION_CHANGED", 409)
        result = (
            host.platform_settings(actor, request_id, account_value)
            if source == "platform"
            else {
                "endpoint": host.provider_endpoint(account_value["provider"]),
                "model": account_value["model"],
                "key": account_value["key"],
            }
        )
        actual = result["model"]
        if free:
            result["_free_output_limit"] = host.free_allowance.OUTPUT_LIMIT
        if source == "platform":
            from task_routing import classify_task, assess_difficulty, judged

            task_type = classify_task(
                text, purpose=purpose, has_images=has_images, has_video=has_video
            )
            difficulty = assess_difficulty(text, purpose=purpose, context_tokens=input_bound or 0)
            routing = (
                {"search_profile": "terminal_research"}
                if terminal_research
                else (
                    {"search_profile": "private_dialogue"}
                    if private_dialogue and host.task_routing.search_requested()
                    else {}
                )
            )
            if private_dialogue and purpose == "dialogue" and terminal_model is None:
                routing["generation_profile"] = "private_dialogue"
            # An addressed channel reply may use the operator's separate channel table.
            if (
                channel_dialogue
                and purpose == "channel-mention"
                and terminal_model is None
            ):
                routing["generation_profile"] = "channel_dialogue"
            subscriber = not development_gift and subscriber_models.entitled(host.ROOT, actor)
            candidates = []
            admission_ids = None
            if sandbox_usage:
                rows = host.platform_request(result, "/models")["models"]
                candidates = rows
                # Automatic selection reaches reserved models only through the upgrade below.
                routing["eligible_ids"] = host.apple_sandbox_usage.eligible_models(
                    rows, subscriber=subscriber and account_value.get("selection") == "manual"
                )
                if (
                    not routing["eligible_ids"]
                    or account_value.get("selection") == "manual"
                    and account_value.get("platform_model") not in routing["eligible_ids"]
                ):
                    raise host.Rejected("MODEL_BUDGET_OR_PRICE_UNAVAILABLE", 409)
            elif not development_gift and host.stripe_billing.enabled():
                rows = host.platform_request(result, "/models")["models"]
                routing["eligible_ids"] = host.model_access.eligible(
                    host.ROOT, actor, account_value, rows, input_bound or len(text.encode()) + 8192
                )
                if (
                    account_value.get("selection") == "manual"
                    and account_value.get("platform_model") not in routing["eligible_ids"]
                ):
                    # Return consent errors before budget errors where applicable.
                    row = next(
                        (r for r in rows if r["id"] == account_value.get("platform_model")), None
                    )
                    if row:
                        try:
                            host.model_access.authorize(account_value, row["model"], "manual")
                        except host.model_access.UsageError as exc:
                            raise host.Rejected(str(exc), 409) from None
                    raise host.Rejected("MODEL_BUDGET_OR_PRICE_UNAVAILABLE", 409)
                if not routing["eligible_ids"]:
                    raise host.Rejected(
                        "MODEL_FREE_UNAVAILABLE" if free else "MODEL_BUDGET_OR_PRICE_UNAVAILABLE",
                        409,
                    )
                candidates = [r for r in rows if r["id"] in routing["eligible_ids"]]
                # On the shared ledger, reject an unfunded route instead of steering
                # the resolver to another model. Keep independent plan restrictions.
                if host.task_budget.enabled() and not host.stripe_billing.subscriptions_enabled():
                    admission_ids = {(row["id"], row["model"]) for row in candidates}
                    del routing["eligible_ids"]
                    candidates = rows
            if mail_content:
                rows = candidates or host.platform_request(result, "/models")["models"]
                permitted = {r["id"] for r in rows if mail_models.allowed(r.get("model"))}
                if "eligible_ids" in routing:
                    permitted.intersection_update(routing["eligible_ids"])
                if not permitted:
                    raise host.Rejected(mail_models.ERROR, 409)
                routing["eligible_ids"] = sorted(permitted)
                candidates = [r for r in candidates if mail_models.allowed(r.get("model"))]
                # The provider's own web search keeps query logs; the reviewed search tools remain.
                routing.pop("search_profile", None)
            upgrade = None
            if (
                subscriber
                and sandbox_usage
                and account_value.get("selection", "auto") == "auto"
                and terminal_model is None
                # Only the judged reply a person is waiting for; background steps stay general.
                and private_dialogue
                and purpose == "dialogue"
                and judged()
                and not (has_video or has_audio)
            ):
                upgrade = subscriber_models.choose(
                    candidates,
                    difficulty,
                    shared_balance(host, actor, sandbox_usage),
                    task_type=task_type,
                    fable=host.model_access.consent(account_value),
                )
            if has_audio:
                audio_rows = host.platform_request(result, "/models")["models"]
                allowed = {
                    r["id"] for r in audio_rows if privacy_av_transport.audio_model(r.get("model"))
                }
                if "eligible_ids" in routing:
                    allowed.intersection_update(routing["eligible_ids"])
                if not allowed:
                    raise host.Rejected("ATTACHMENT_MODEL", 409)
                routing["eligible_ids"] = sorted(allowed)
            request = {
                "mode": account_value.get("selection", "auto"),
                "model_id": account_value.get("platform_model", ""),
                "complexity": "standard" if task_type == "general" else "complex",
                "task_type": task_type,
                "difficulty": difficulty,
                **routing,
                "allowed_pools": ["general"]
                + (
                    account_value.get("auto_premium_pools", [])
                    if host.model_access.enabled()
                    else []
                ),
            }
            route = None
            if upgrade is not None:
                # Name the model for this one subscriber; shared automatic routes stay as they are.
                route = host.platform_request(
                    result,
                    "/resolve",
                    {
                        **request,
                        "mode": "manual",
                        "model_id": upgrade["id"],
                        "eligible_ids": [upgrade["id"]],
                        "allowed_pools": sorted({"general", host.model_access.pool(upgrade["model"])}),
                    },
                )
                if (
                    route.get("model_id") != upgrade["id"]
                    or route.get("actual_model") != upgrade["model"]
                ):
                    raise host.Rejected("MODEL_FUNDING_MISMATCH", 409)
                route = {**route, "reason": "subscriber_policy"}
            if route is None or "search_profile" in request and route.get("web_search") is not True:
                general = host.platform_request(result, "/resolve", request)
                # A question that needs the web goes to a model that can search it.
                if route is None or general.get("web_search") is True:
                    route, upgrade = general, None
            if not all(
                type(route.get(k)) is str and route[k]
                for k in ("model", "actual_model", "model_id", "revision")
            ):
                raise host.Rejected("PLATFORM_UNAVAILABLE", 503)
            if admission_ids is not None and (
                (route["model_id"], route["actual_model"]) not in admission_ids
                or request["mode"] == "manual" and route["model_id"] != request["model_id"]
            ):
                raise host.Rejected("MODEL_BUDGET_OR_PRICE_UNAVAILABLE", 409)
            if terminal_model is not None and (
                host.model_access.pool(route["actual_model"]) != "general"
                or terminal_model != "auto"
                and route["model_id"] != terminal_model
            ):
                raise host.Rejected("MODEL_FUNDING_MISMATCH", 409)
            if (
                sandbox_usage
                and upgrade is None
                and route["model_id"] not in routing["eligible_ids"]
            ):
                raise host.Rejected("MODEL_FUNDING_MISMATCH", 409)
            if has_audio and (
                route["model_id"] not in routing["eligible_ids"]
                or not privacy_av_transport.compatible_route(result["endpoint"], route)
            ):
                raise host.Rejected("ATTACHMENT_MODEL", 409)
            result["model"] = route["model"]
            actual = route["actual_model"]
            result["_web_search"] = route.get("web_search") is True
            result["_search_input_bound"] = (
                65536 if result["_web_search"] and actual.startswith("claude-") else 0
            )
            # Operator-set Claude tier for this route. Free allowance keeps its own ceiling.
            if not free:
                if type(route.get("output_limit")) is int and 8192 < route["output_limit"] <= 64000:
                    result["_output_limit"] = route["output_limit"]
                if (
                    type(route.get("response_timeout")) is int
                    and 90 < route["response_timeout"] <= 300
                ):
                    result["_response_timeout"] = route["response_timeout"]
                if type(route.get("reply_limit")) is int and 16000 < route["reply_limit"] <= 32000:
                    result["_reply_limit"] = route["reply_limit"]
            if upgrade is not None:
                # These models think before answering; wait as long as the gateway does.
                result.setdefault("_response_timeout", subscriber_models.RESPONSE_TIMEOUT)
            result["_selection"] = {k: route[k] for k in ("actual_model", "model_id", "revision")}
            result["_selection"].update(
                {k: route[k] for k in ("task_type", "reason", "policy_version") if k in route}
            )
        if mail_content and not mail_models.allowed(actual):
            raise host.Rejected(mail_models.ERROR, 409)
        # The subscription, not an account setting, is what opens these models.
        reserved = source == "platform" and subscriber_models.reserved(actual)
        subscriber = reserved and subscriber
        try:
            category = host.model_access.pool(actual)
            if reserved and not subscriber and category == "general":
                raise host.model_access.UsageError("MODEL_SUBSCRIPTION_REQUIRED")
            host.model_access.authorize(
                account_value,
                actual,
                account_value.get("selection", "auto"),
                subscriber=subscriber,
            )
            if sandbox_usage:
                meter_journal = host.apple_sandbox_usage.journal(host.ROOT, actor, category)
                meter_journal.read("personal", actor)
            elif development_gift:
                if source != "platform" or category != "general" or reserved:
                    raise host.model_access.UsageError("DEVELOPMENT_GIFT_FUNDING_CHANGED")
                if host.WEEKLY_USAGE:
                    meter_journal = gift_journal
                else:
                    meter_journal = host.development_tokens.DevelopmentJournal(host.ROOT, actor)
                    meter_journal.read("personal", actor)
            elif category != "general" or host.stripe_billing.enabled():
                if not host.WEEKLY_USAGE:
                    raise host.model_access.UsageError("MODEL_QUOTA_UNAVAILABLE")
                meter_journal = host.model_access.journal(host.ROOT, actor, category, actual)
                # Validate entitlement before persisting a turn or attaching user files.
                meter_journal.read("personal", actor)
            else:
                meter_journal = host.usage_journal(source)
            if metered:
                result["_meter"] = host.MeteredCall(
                    meter_journal,
                    "personal",
                    actor,
                    task=task,
                    purpose=purpose,
                    model=actual,
                    fit_free_output=free,
                    before_dispatch=(
                        host.model_access.guard(
                            host,
                            actor,
                            account_value.get("model_access_revision", ""),
                            actual,
                            account_value.get("selection", "auto"),
                            subscriber=subscriber,
                            funding=funding,
                        )
                        if sandbox_usage
                        or development_gift
                        or category != "general"
                        or host.stripe_billing.enabled()
                        else None
                    ),
                )
                result["_meter"].before_dispatch = mail_models.guard(
                    host.ROOT, actor, mail_thread, actual,
                    getattr(result["_meter"], "before_dispatch", None),
                )
        except host.model_access.UsageError as exc:
            raise host.Rejected(str(exc), 409) from None
        if source == "platform" and result.get("_meter") is not None:
            # These optional paths historically required an existing dedicated
            # meter. A newly metered primary account has no implicit permission.
            from guduu_personal.accounts import dispatch_policy

            result["_optional_dispatch"] = tuple(
                feature for feature in ("plain_chat", "room_memory", "amplifier", "tools")
                if sandbox_usage or development_gift or dispatch_policy.permits(host, feature)
            )
            result["_meter"].privacy_authority = result.get("_privacy_authority")
            result["_meter"].route_metadata = result.get("_selection", {})
            try:
                from guduu_personal.models import shadow_routing

                shadow_routing.observe(
                    result["_meter"], mode=request["mode"], kind=task_type, difficulty=difficulty,
                    special=(purpose != "dialogue" or terminal_model is not None
                             or terminal_research or channel_dialogue or free),
                    restricted=mail_content,
                    media=has_images or has_audio or has_video,
                    constrained=upgrade is not None or "search_profile" in request,
                )
            except Exception:
                # Optional diagnostics must never invalidate an admitted route.
                pass
            from receipt_evidence import not_dispatched_verifier

            if getattr(host, "PLATFORM_PATH", None) is not None:
                result["_meter"].not_dispatched_verifier = not_dispatched_verifier(host.PLATFORM_PATH, actor)
        if source == "platform" and (host.WEEKLY_USAGE or sandbox_usage or development_gift):
            from receipt_evidence import make_dispatch_authorization

            result["_meter"].dispatch_authorization = make_dispatch_authorization(
                host.PLATFORM_PATH,
                actor,
                request_id,
                result["_selection"],
                (
                    host.model_access.claims(account_value, subscriber=subscriber)
                    if host.model_access.enabled() or subscriber
                    else None
                ),
            )
        def refresh(*args, **kwargs):
            if isolated_source(host.ROOT, actor) != funding:
                raise host.Rejected("MODEL_FUNDING_MISMATCH", 409)
            return host.model_settings(*args, **kwargs)

        if not funding and host.stripe_billing.enabled() and input_bound is None:

            def final_route(messages):
                bound = len(host.json.dumps(messages, ensure_ascii=False).encode()) + 4096
                final = refresh(
                    actor,
                    account_value,
                    host.uuid.uuid4().hex,
                    task=task,
                    purpose=purpose,
                    text=text,
                    has_images=has_images,
                    has_video=has_video,
                    has_audio=has_audio,
                    input_bound=bound,
                    terminal_model=terminal_model,
                    private_dialogue=private_dialogue,
                    channel_dialogue=channel_dialogue,
                    terminal_research=terminal_research,
                    mail_content=mail_content,
                )
                result.update(final)
                return final

            result["_final_route"] = final_route
        elif result.get("_meter") is not None and input_bound is None and terminal_funding is None:
            result["_step_settings"] = lambda: refresh(
                actor,
                account_value,
                host.uuid.uuid4().hex,
                task=task,
                purpose=purpose,
                text=text,
                has_images=has_images,
                has_video=has_video,
                has_audio=has_audio,
                private_dialogue=private_dialogue,
                channel_dialogue=channel_dialogue,
                mail_content=mail_content,
            )
        return result

    def timed_model_settings(*args, **kwargs):
        from guduu_personal.execution import execution_trace

        with execution_trace.timed("model_route"):
            return model_settings(*args, **kwargs)

    return timed_model_settings
