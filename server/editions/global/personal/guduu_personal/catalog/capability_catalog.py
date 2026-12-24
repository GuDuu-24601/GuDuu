# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Owner-scoped capability discovery. Descriptions never grant execution authority."""

from functools import lru_cache
from pathlib import Path
import json
import time
from guduu_personal.goals import goal_operations
from guduu_personal.catalog import native_capabilities
from guduu_personal.connectors import mcp_connections
from guduu_personal.catalog import launch_policy

from .definitions import PROVIDERS


def connections(account):
    # Reuse exactly the projections consumed by connector screens and execution guards.
    import guduu_personal.domain_imports as importlib

    return {
        name: importlib.import_module(name + "_connection").projection(account)
        for name in PROVIDERS
    }


# Existing routes only. They remain responsible for schema, consent and authorization.
from .definitions import SERVICES


from .definitions import PLANNED_CONNECTORS


def row(
    identifier,
    purpose,
    entry,
    actions,
    mode,
    verification,
    limits,
    status="available",
    reason="",
    cost="none",
):
    return dict(
        id=identifier,
        purpose=purpose,
        entry=entry,
        actions=actions,
        execution=mode,
        verification=verification,
        limits=limits,
        state=status,
        reason=reason,
        cost=cost,
        authority="existing_handler_rechecks",
        network_health="not_probed",
    )


def project(account, surface=None, worker=None, send_readiness=None):
    states = connections(account)
    items = []
    items.append(
        row(
            "privacy.media_egress",
            "Inspect video/audio and native speech protection limits",
            "main_chat",
            [],
            "manual_only",
            "Required-mode video/audio refusal before personal task mutation and final HTTP guard; native candidate speech is on-device-only",
            "Bounded WAV/MP4 redaction requires a configured broker; native editing and playback confirmation join exact approved bytes to the full-payload one-use gateway review. Audio requires operator-declared model compatibility; real provider acceptance is pending. Native transcription requires device/language support and never silently falls back to cloud; use typed input if unavailable. Device support is not probed by the server.",
            status="candidate",
            reason="Physical speech/media acceptance and other native/service surfaces pending",
        )
    )
    from guduu_personal.files import media_broker_client

    items.append(
        row(
            "privacy.av_preview",
            "Mask explicit audio intervals or video regions and review exact local media bytes",
            "main_chat",
            ["privacy_av_prepare", "privacy_av_status", "privacy_av_confirm", "privacy_av_attach"],
            "explicit_preview_confirmation",
            "Account/thread/revision and source/result digest binding; encrypted ten-minute preview; separate fixed-image no-network broker",
            "PCM16 WAV mono/stereo 8-48kHz or H264 MP4 up to 1280x720; 4MB and 30 seconds. WAV intervals are silenced; video boxes cover all frames and ALL audio is removed. No automatic detection or transcription. No model calls or usage reservation. Native editor and playback confirmation attach exact reviewed bytes only while full privacy protection is required; a separate full-payload review is mandatory before dispatch. Audio wire model IDs must be declared in GUDUU_PRIVACY_AUDIO_MODELS, empty by default; configuration does not certify real-provider support. Missing broker or unsupported input fails closed; read status after uncertain replies, do not auto-retry.",
            status=(
                "configured_not_verified" if media_broker_client.configured() else "not_configured"
            ),
            reason="" if media_broker_client.configured() else "MEDIA_BROKER_UNAVAILABLE",
        )
    )
    from guduu_personal.office import office_broker_client

    items.append(
        row(
            "privacy.office_preview",
            "Convert Office in a separate immutable no-network container and review PDF plus exact extracted text",
            "main_chat",
            [
                "privacy_office_prepare",
                "privacy_office_status",
                "privacy_office_confirm",
                "privacy_office_attach",
            ],
            "explicit_device_review",
            "Account/thread/revision/source and PDF digests; encrypted preview; confirmed text-only attachment",
            "DOCX/XLSX/PPTX up to 4MB, 40 pages, 12000 text characters; no automatic redaction. Binary Office/PDF is not sent to models. No automatic retry; read status or regenerate. Broker required; configuration is not health verification.",
            status=(
                "configured_not_verified" if office_broker_client.configured() else "not_configured"
            ),
            reason="" if office_broker_client.configured() else "OFFICE_BROKER_UNAVAILABLE",
        )
    )
    items.append(
        row(
            "privacy.media_preview",
            "Prepare and confirm a locally masked image preview",
            "main_chat",
            [
                "privacy_media_prepare",
                "privacy_media_confirm",
                "privacy_media_status",
                "privacy_media_attach",
            ],
            "explicit_preview_confirmation",
            "Authenticated account/thread/revision; Linux isolated worker required",
            "Explicit opaque regions only; no automatic detection. Preview expires after ten minutes. "
            "Confirmation binds exact PNG digest and grants no cloud send permission. Unsupported hosts fail closed.",
            status="candidate",
            reason="Native region editor and exact-image full-payload approval candidate; physical acceptance pending",
        )
    )
    from guduu_personal.privacy import privacy_pairing

    items.append(
        row(
            "privacy.device_pairing",
            "Register and revoke this device signing key for privacy approvals",
            "main_chat",
            (
                ["privacy_pair_begin", "privacy_pair_activate", "privacy_pair_revoke", "privacy_enroll_begin", "privacy_enroll_activate"]
                if privacy_pairing.required()
                else []
            ),
            "confirmed_device_action",
            "Authenticated node account, possession signature and live privacy_pairing projection",
            "No model calls or provider spending. First device registration follows authenticated login with possession proof; existing records require explicit recovery. Per-request signature still required. "
            "Node loopback gateway only; no remote Mac tunnel. Revocation invalidates pending approval at dispatch.",
            status="available" if privacy_pairing.required() else "not_configured",
            reason=(
                ""
                if privacy_pairing.required()
                else "Device approval enrollment disabled by node configuration"
            ),
        )
    )
    from guduu_personal.privacy import privacy_boundary; from guduu_personal.privacy import privacy_mode

    privacy_required = privacy_boundary.required()
    gateway_declared = bool(privacy_mode.bridge_file())
    gateway_state = (
        ("configured_not_verified" if gateway_declared else "not_configured")
        if privacy_required
        else "not_enabled"
    )
    items.append(
        row(
            "privacy.local_gateway",
            "Inspect the node-local Sovereign AI privacy gateway",
            "main_chat",
            [],
            "per_request_review",
            "Existing task review and one-use payload receipt; configuration alone proves neither health nor successful protection",
            "Implemented node-loopback gateway with account-bound payload review and original-task recovery. "
            "Required mode rejects unsupported payloads and unavailable gateway dispatch rather than bypassing review. "
            "Device enrollment and request signatures are checked separately when required. "
            "Media needs its corresponding reviewed converter and supported model. "
            "This is not a remote Mac tunnel or a claim that every native SDK request is protected. "
            "Local-only attachments stay on device. Never ask for their contents in chat. "
            "Unknown results must be read back, never automatically replayed.",
            status=gateway_state,
            reason=(
                "Gateway configuration is declared; inspect the original task for device approval and dispatch evidence"
                if privacy_required and gateway_declared
                else (
                    "Required privacy has no gateway credential configuration; dispatch remains blocked"
                    if privacy_required
                    else "Node privacy enforcement is disabled; implementation is present"
                )
            ),
        )
    )
    items[-1]["recovery"] = {
        "kind": "open",
        "target": "main_chat",
        "available": privacy_required and gateway_declared,
    }
    items[-1]["enforcement_required"] = privacy_required
    items[-1]["gateway_configuration_declared"] = gateway_declared
    items[-1]["device_approval_required"] = privacy_pairing.required()
    items[-1]["gateway_location"] = "node_loopback"
    items[-1]["remote_mac_tunnel"] = False
    items[-1]["complete_payload_verified"] = False
    items[-1]["egress_contract"] = "sovereign-egress-v1"
    items[-1][
        "unsupported_media_policy"
    ] = "reject_before_routing_or_reservation_when_privacy_required"
    items[-1][
        "unsupported_converter_policy"
    ] = "office_requires_separate_fixed_image_broker; image_preview_requires_landlock_seccomp"
    from guduu_personal.prompts import prompt_amplifier_api

    items.append(
        row(
            "composer.amplify",
            "Prepare an advisory intent specification without sending the draft",
            "main_chat",
            ["amplify", "amplify_status", "amplify_context", "amplify_context_check"],
            "explicit_draft_request",
            "Original draft digest and validated proposal; never execution evidence",
            "Draft by default; explicit opt-in to at most three current-thread user messages with IDs and text digests. Explicit picker also supports same-account personal threads and parsed text attachments; explicit client-extracted image/scan text (not verified original images), explicitly selected uploaded Office text, images and one video up to 60 seconds; no rooms or external fetches. Visible review required. Silent mode separately gated. "
            "At most two distinct tiers per 10 seconds; expired or uncertain attempts never replay.",
            status="requires_preflight" if prompt_amplifier_api.enabled() else "not_enabled",
            reason="Requires enabled account, current thread/revision, consent and metered model; quality and latency gates pending",
            cost="existing_model_budget",
        )
    )
    items[-1]["context_policy"] = "selected_user_turns_v1"
    items[-1]["source_picker"] = "personal_text_sources_v2"
    items[-1]["local_sources"] = "client_extraction_v1"
    items[-1]["media_sources"] = "selected_media_v1"
    items[-1]["source_upload_action"] = "attachment_upload"
    items[-1]["recovery"] = {"kind": "original_draft", "available": True}
    items.append(
        row(
            "diagnostics.replay",
            "Record one explicitly selected main-AI request for offline replay",
            "main_chat",
            ["execution_replay", "execution_replay_delete"],
            "explicit_per_request_opt_in",
            "Owner-scoped encrypted original model and tool transcript; offline input/output match",
            "Default off. Set record_replay=true only on the expressly selected send. 24-hour retention. Export contains sensitive original context. Deleted or forgotten sources are unavailable. Never re-execute external writes or spend model tokens. No retrospective reconstruction.",
        )
    )
    for name, spec in goal_operations.CATALOG.items():
        provider = name.split(".")[0]
        provider = "google" if provider in ("gmail", "calendar", "drive") else provider
        if name == "runtime.wait":
            item = row(
                name,
                spec["description"],
                "goals",
                [],
                "approved_goal_operation",
                "Elapsed deadline or explicit review",
                "The worker resumes dependent steps only while their grant is active",
                "requires_preflight",
                "Node worker and an approved plan required",
                spec["cost"],
            )
            item.update(
                arguments=spec["fields"],
                acceptance=["review", "elapsed"],
                recovery={"kind": "open", "target": "goals"},
            )
            items.append(item)
            continue
        if provider == "mcp":
            saved = account.get("mcp_connections", {}).get("context7", {})
            state = "requires_preflight" if saved.get("enabled") else "connection_required"
            reason = "Only the configured Context7 documentation tools are supported"
            recovery = {"kind": "open", "target": "mcp"}
        elif provider == "cloud":
            state = "requires_preflight"
            reason = (
                "Check owned workspace, active task, private membership, entitlement and executor"
            )
            recovery = {"kind": "open", "target": "workspaces"}
        else:
            v = states[provider]
            readable = (
                v.get("gmail_readable")
                if name == "gmail.read"
                else (
                    v.get("youtube_readable")
                    if name == "google.youtube"
                    else (
                        v.get(name.split(".")[0] + "_readable")
                        if name in ("calendar.list", "drive.list")
                        else v.get("readable", v.get("status") == "connected")
                    )
                )
            )
            state = (
                "available"
                if readable
                else (
                    "not_configured"
                    if not v.get("configured")
                    else (
                        "permission_required"
                        if v.get("status") == "connected"
                        else "connection_required"
                    )
                )
            )
            reason = (
                "Current account binding allows a read; actual result still requires execution"
                if readable
                else "Check provider configuration, connection and service-specific scope"
            )
            recovery = {
                "kind": "connection",
                "provider": provider,
                "action": (
                    "google_gmail_start"
                    if name == "gmail.read"
                    else (
                        "google_" + name.split(".")[0] + "_start"
                        if name in ("calendar.list", "drive.list")
                        else provider + "_start"
                    )
                ),
                "available": bool(v.get("configured")),
            }
        item = row(
            name,
            spec["description"],
            "workspaces" if provider == "cloud" else "connectors",
            [],
            "approved_goal_operation",
            spec["predicate"] + " or explicit review",
            "Only exact approved parameters; partial results require review",
            state,
            reason,
            spec["cost"],
        )
        item.update(
            arguments=spec["fields"], acceptance=["review", spec["predicate"]], recovery=recovery
        )
        if provider == "cloud":
            import re

            item["targets"] = [
                {
                    "workspace": v["id"],
                    "state": "paused" if v.get("paused_at_event") else "requires_preflight",
                }
                for v in account.get("coding_workspaces", [])
                if type(v) is dict
                and type(v.get("id")) is str
                and re.fullmatch("[a-f0-9]{32}", v["id"])
            ][:20]
        items.append(item)
    mail = states["google"]
    items.append(
        row(
            "gmail.send",
            "Prepare and explicitly confirm a plain-text email",
            "main_chat",
            [
                "google_gmail_send_start",
                "gmail_send",
                "gmail_check",
                "gmail_schedule",
                "gmail_schedule_cancel",
            ],
            "confirmed_exact_draft",
            "Gmail send receipt or unique sent-message readback",
            "In a standard private chat compose locally, then review recipients, subject, body and attachments before sending. Strict mode retains model-request review. One primary recipient with optional explicit CC/BCC, at most 20 unique recipients total; every address must be displayed and confirmed. Up to 3 explicitly selected original chat uploads, 4 MiB each and 8 MiB total, displayed and confirmed. Owner-confirmed scheduling from 30 seconds to 30 days ahead with an explicit timezone; cancellable before dispatch. Changed access, missing originals or more than 15 minutes overdue blocks sending and needs fresh confirmation. Unknown sends never replay",
            "available" if mail.get("gmail_sendable") else "permission_required",
            "Sending requires its own Gmail OAuth scope",
            "provider_quota",
        )
    )
    items[-1]["recovery"] = {
        "kind": "connection",
        "provider": "google",
        "action": "google_gmail_send_start",
        "available": bool(mail.get("configured")),
    }
    slack = states["slack"]
    items.append(
        row(
            "slack.message",
            "Prepare and explicitly confirm a plain-text Slack message",
            "main_chat",
            [
                "connector_write_prepare",
                "connector_write_confirm",
                "connector_write_status",
                "connector_write_recover",
                "connector_write_cancel",
            ],
            "confirmed_exact_draft",
            "Exact provider message readback; never recipient-read confirmation",
            "Only an existing joined public channel; exact workspace, sender, destination and full text shown before confirmation. No private channels, direct messages, attachments or scheduled sends. Unknown results only allow read-only recovery; never automatic resend.",
            (
                "requires_preflight"
                if slack.get("writeable")
                else "permission_required" if slack.get("configured") else "not_configured"
            ),
            "Sending requires separate chat:write authorization and current membership",
            "provider_quota",
        )
    )
    items[-1]["recovery"] = {
        "kind": "connection",
        "provider": "slack",
        "action": "slack_write_start",
        "available": bool(slack.get("configured")),
    }
    gh = states["github"]
    items.append(
        row(
            "github.issue",
            "Prepare and explicitly confirm creation of one GitHub issue",
            "main_chat",
            [
                "connector_write_prepare",
                "connector_write_confirm",
                "connector_write_status",
                "connector_write_recover",
                "connector_write_cancel",
            ],
            "confirmed_exact_draft",
            "Exact issue ID, author, repository, title and body readback",
            "Only the selected repository with current GitHub App Issues write permission. No code, PRs, labels or assignees. Lost creation response remains unconfirmed without an exact returned issue ID; never automatic resend.",
            (
                "requires_preflight"
                if gh.get("status") == "connected"
                else "connection_required" if gh.get("configured") else "not_configured"
            ),
            "Read access does not establish Issues write permission",
            "provider_quota",
        )
    )
    items[-1]["recovery"] = {
        "kind": "connection",
        "provider": "github",
        "action": "github_start",
        "available": bool(gh.get("configured")),
    }
    for provider, operation, purpose, limits in (
        (
            "notion",
            "notion.append",
            "Append one confirmed text paragraph to an explicitly selected Notion page",
            "At most 2000 characters. Page sharing and Insert content capability required; a readable page does not prove write permission. Verify returned block ID, parent and exact text.",
        ),
        (
            "dropbox",
            "dropbox.create_text",
            "Create one confirmed text file in Dropbox",
            "Only .txt/.md/.csv/.json, at most 10000 characters. Separate files.content.write grant. No overwrite, autorename or folder creation. Verify file ID, revision, path and content hash.",
        ),
    ):
        connection = states[provider]
        status = (
            "requires_preflight"
            if connection.get("status") == "connected"
            else "connection_required" if connection.get("configured") else "not_configured"
        )
        if (
            provider == "dropbox"
            and connection.get("status") == "connected"
            and not connection.get("writeable")
        ):
            status = "permission_required"
        items.append(
            row(
                operation,
                purpose,
                "main_chat",
                [
                    "connector_write_prepare",
                    "connector_write_confirm",
                    "connector_write_status",
                    "connector_write_recover",
                    "connector_write_cancel",
                ],
                "confirmed_exact_draft",
                "Exact provider resource readback",
                limits
                + " Lost write responses without a resource ID stay unconfirmed; never resend.",
                status,
                "Explicit target and full content confirmation required",
                "provider_quota",
            )
        )
        items[-1]["recovery"] = {
            "kind": "connection",
            "provider": provider,
            "action": provider + "_write_start" if provider == "dropbox" else "notion_start",
            "available": bool(connection.get("configured")),
        }
    items.append(
        row(
            "connector_recovery",
            "Recheck confirmed connector writes with uncertain results",
            "goals",
            ["connector_write_list", "connector_write_recover"],
            "existing_confirmed_write",
            "Read-only provider result verification and retained history. A summary receipt cannot prove an external write.",
            "At most four automatic checks, at least 30 minutes apart, starting after five minutes. Never dispatch or replay; revoked access, deleted source or exhausted checks require owner action.",
            "requires_preflight",
            "Worker health must be checked separately",
            "provider_quota",
        )
    )
    x = states["x"]
    items.append(
        row(
            "x.timeline",
            "Read authorized X timeline",
            "connectors",
            [],
            "explicit_conversation_request",
            "Returned timeline and metering receipt",
            "No posting, liking or deletion; no automatic goal adapter",
            "requires_preflight" if x["timeline_readable"] else "connection_required",
            "Existing X quota and authorization checks required",
            "metered_provider",
        )
    )
    items[-1]["recovery"] = {
        "kind": "connection",
        "provider": "x",
        "action": "x_start",
        "available": bool(x["configured"]),
    }
    for service in ("calendar", "drive"):
        g = states["google"]
        items.append(
            row(
                service + ".read",
                "Read authorized Google " + service,
                "connectors",
                ["google_" + service + "_start"],
                "existing_service_scope",
                "Provider result with scoped identity",
                "Bounded index and exact returned resource IDs",
                (
                    "requires_preflight"
                    if g.get(service + "_readable")
                    else "permission_required" if g["status"] == "connected" else g["status"]
                ),
                "Separate service OAuth scope",
                "provider_quota",
            )
        )
        for mode in (
            ("create", "update", "delete")
            if service == "calendar"
            else ("create_text", "update_text", "trash")
        ):
            items.append(
                row(
                    service + "." + mode,
                    "Confirm Google " + service + " " + mode,
                    "main_chat",
                    [
                        "connector_write_prepare",
                        "connector_write_confirm",
                        "connector_write_status",
                        "connector_write_recover",
                        "connector_write_cancel",
                    ],
                    "confirmed_exact_draft",
                    "Exact resource/content readback",
                    "Calendar owners only; Drive writes only app-accessible files; no automatic uncertain resend",
                    (
                        "requires_preflight"
                        if g.get(service + "_writeable")
                        else "permission_required" if g["status"] == "connected" else g["status"]
                    ),
                    "Separate write scope and exact preview",
                    "provider_quota",
                )
            )
            items[-1]["recovery"] = {
                "kind": "connection",
                "provider": "google",
                "action": "google_" + service + "_write_start",
                "available": bool(g["configured"]),
            }
    for name, spec in SERVICES.items():
        purpose, entry, actions, mode, verification, limits = spec
        items.append(
            row(
                name,
                purpose,
                entry,
                actions,
                mode,
                verification,
                limits,
                status=(
                    "requires_preflight"
                    if name in ("reminders", "tasks", "goal_heartbeat")
                    else "available"
                ),
                reason=(
                    "Worker/device delivery or task runtime has not been probed"
                    if name in ("reminders", "tasks", "goal_heartbeat")
                    else ""
                ),
                cost=(
                    "existing_model_or_task_budget"
                    if name
                    in (
                        "files",
                        "tasks",
                        "goals",
                        "skills",
                        "interests",
                        "goal_replanning",
                        "goal_heartbeat",
                    )
                    else "none"
                ),
            )
        )
    from guduu_personal.goals import goal_parallel

    for item in items:
        if item["id"] == "goals":
            item["execution_policy"] = goal_parallel.contract()
    from guduu_personal.memory import history_recall

    for item in items:
        if item["id"] == "dialogue_tools":
            item.update(
                state="requires_preflight",
                reason="Requires an eligible ordinary dialogue and a fresh authorized meter per model step",
                cost="existing_model_budget_per_step",
            )
        if item["id"] == "goal_replanning":
            from guduu_personal.goals import goal_replanning

            item["preferences"] = goal_replanning.settings(account)
        if item["id"] == "history_recall":
            item["preferences"] = history_recall.settings(account)
        if item["id"] == "goal_heartbeat":
            item["interval_seconds"] = (
                1800  # Legacy nominal interval; the owner projection gives the active cadence.
            )
            item["schedule_source"] = "goal_heartbeat projection for the current owner and time"
            item["worker_state"] = (worker or {}).get("state", "not_observed")
            item["state"] = (
                "available" if item["worker_state"] == "running" else "requires_preflight"
            )
            item["reason"] = (
                "Heartbeat worker " + item["worker_state"] + "; check history is authoritative"
            )
        if item["id"] == "reminders":
            item["worker_state"] = (worker or {}).get("state", "not_observed")
            item["delivery"] = (worker or {}).get("delivery", {})
            item["reason"] = (
                "Worker "
                + item["worker_state"]
                + "; physical notification delivery is not verified"
            )
        if item["id"] == "interests":
            item["preferences"] = {
                "automatic_enabled": bool(
                    account.get("feed_interest_discovery", {}).get("enabled", True)
                )
            }
        if item["id"] == "skills":
            item["preferences"] = {"auto_discovery_enabled": bool(account.get("skill_auto", True))}
    for provider in mcp_connections.projection(account)["providers"]:
        usable = provider["available"]
        state = (
            "requires_preflight"
            if usable and provider["status"] == "connected"
            else "connection_required" if usable else "not_implemented"
        )
        items.append(
            row(
                "mcp." + provider["id"],
                provider["purpose"],
                "mcp",
                [],
                "existing_flow" if usable else "unavailable",
                "Provider response after permission checks",
                "Only operator-allowlisted tools",
                state,
                "MCP and native provider connectors are distinct",
                "provider_quota",
            )
        )
    # Include every native feature, without inventing a device session on web/background calls.
    native = {v["id"]: v for v in (surface or {}).get("features", [])}
    for key, availability in native_capabilities.V2_FEATURES.items():
        reported = native.get(key)
        status = (
            "unavailable"
            if availability == "unavailable"
            else "device_required" if not reported else reported["availability"]
        )
        access = (
            "unavailable"
            if availability == "unavailable"
            else "confirmed_device_action" if reported else "device_required"
        )
        items.append(
            row(
                "device." + key,
                "Open or use the " + key + " native screen",
                key,
                [],
                access,
                "Device receipt; opened is not business completion",
                "Only actions in the validated current device report",
                status,
            )
        )
    import re

    if send_readiness is not None:
        usage = next(item for item in items if item["id"] == "usage")
        usage["send_readiness"] = dict(send_readiness)
        usage["reason"] = "Current send admission: " + send_readiness["reason"]
        if send_readiness.get("reset_at"):
            usage["reason"] += (
                "; next reset at Unix timestamp "
                + str(send_readiness["reset_at"])
                + " (UTC); refresh before sending"
            )
    for name in PLANNED_CONNECTORS:
        identifier = "planned." + re.sub("[^a-z0-9]+", "_", name.lower()).strip("_")
        items.append(
            row(
                identifier,
                name,
                "connectors",
                [],
                "unavailable",
                "None",
                "Catalog entry only; no account authorization or execution adapter",
                "not_implemented",
            )
        )
    local = "app.local_file" in (surface or {}).get("actions", [])
    items.append(
        row(
            "device.local_files",
            "Read, create, replace or remove a selected local text file",
            "permissions",
            ["app.local_file"] if local else [],
            "system_folder_picker_and_exact_confirmation",
            "Version check, durable encrypted operation journal and local readback",
            "One filename in a user-selected folder; UTF-8 up to 64000 bytes. No paths from the model, symlinks or blind retries. Contents remain on the device unless separately shared.",
            "requires_preflight" if local else "unavailable",
            "Use a supporting client and select the folder through the operating system",
        )
    )
    mac = (surface or {}).get("mac_operations", {})
    for name, title in (
        ("app.mac_command", "Run an exact confirmed Mac command"),
        ("app.mac_screen", "Capture the primary Mac display for local review"),
    ):
        supported = name in (surface or {}).get("actions", [])
        state = (
            "permission_required"
            if supported and name == "app.mac_screen" and mac.get("screen") != "granted"
            else "requires_preflight" if supported else "unavailable"
        )
        items.append(
            row(
                "device." + name.split(".")[1],
                title,
                "permissions",
                [name] if supported else [],
                "exact_device_confirmation",
                "Local process exit/output or screenshot preview; no automatic sharing",
                "Mac only. Commands use an isolated workspace, clean environment, no network, 30 seconds and bounded output. Screen capture requires OS permission. Unknown operations are not repeated.",
                state,
                "Use a supporting Mac client; check its current OS permission state",
            )
        )
    terminal = (surface or {}).get("terminal_local")
    is_mac = (surface or {}).get("platform") == "mac_catalyst"
    items.append(
        row(
            "terminal.local.session",
            "Open Mac Gemini coding or join its LAN session",
            "cli",
            ["app.open"] if terminal else [],
            (
                "system_folder_selection_cli_tool_and_per_request_content_approval"
                if is_mac
                else "explicit_same_account_lan_pairing"
            ),
            "Verified session state; code changes require command/file receipts",
            "Mac executes the bundled Gemini CLI; iPhone/iPad share that session. No cloud computer, public relay, external shell access or automatic replay. Stop sharing to revoke remote control. Each model payload requires separate confirmation on Mac; the phone displays the pending confirmation state.",
            "requires_preflight" if terminal else "device_required",
            (
                "Current local state: " + terminal["status"]
                if terminal
                else "Open a supporting native client"
            ),
            "Existing account and model pricing; no free credits or separate Google login",
        )
    )
    from guduu_personal.terminal.douyin_local import capability

    items.append(capability(surface, row))
    items.append(
        row(
            "system.arbitrary_control",
            "Arbitrary device or operating-system control",
            "permissions",
            [],
            "unavailable",
            "None",
            "Unrestricted control is not granted by this catalog; specific Mac command and screen operations use their own confirmed adapters; local file cards use a system-selected folder and exact confirmation. Supported native settings use their own confirmed device cards.",
            "not_implemented",
        )
    )
    if not account.get("enabled"):
        for item in items:
            item.update(state="account_disabled", reason="Enable Main AI before execution")
    return {
        "version": 1,
        "worker": worker or {"state": "not_observed"},
        "observed_at": time.time(),
        "state_source": "current_account_and_validated_device_report",
        "items": launch_policy.filter_items(items),
        "release": launch_policy.summary(),
    }


def feature_guide():
    if launch_policy.policy() is not None:
        return (Path(__file__).resolve().parents[2] / "launch/personal-v1-guide.md").read_text()
    path = Path(__file__).resolve().parents[2] / "product_skills/guduu-feature-guide/SKILL.md"
    return path.read_text(encoding="utf-8").split("\n---\n", 1)[1].strip()


def compact_entries(entries):
    """Encode the same catalog fields once per column and share repeated recovery cards."""
    fields = list(dict.fromkeys(key for entry in entries for key in entry))
    dictionaries = {key: [] for key in ("recovery", "state", "execution", "entry", "cost")}
    rows = []
    for entry in entries:
        row = []
        for key in fields:
            value = entry.get(key)
            if key in dictionaries and value is not None:
                choices = dictionaries[key]
                if value not in choices:
                    choices.append(value)
                value = choices.index(value)
            row.append(value)
        while row and row[-1] is None:
            row.pop()
        rows.append(row)
    return {"columns": fields, "values_by_column": dictionaries, "rows": rows}


def prompt(catalog, compact=False, selected=(), request=None, judgment=None):
    # Keep discovery bounded; detailed schemas are supplied by the existing operation flows.
    fields = (
        "id",
        "purpose",
        "state",
        "reason",
        "execution",
        "cost",
        "entry",
        "limits",
        "recovery",
        "targets",
        "preferences",
        "delivery",
    )
    if compact:
        fields = ("id", "purpose", "state", "reason", "execution", "entry", "recovery", "cost")
    entries = [
        {k: v[k] for k in fields if k in v}
        for v in launch_policy.filter_items(catalog["items"])
        if not v["id"].startswith(("device.", "planned."))
    ]
    if compact and selected:
        for item in entries:
            if item["id"] in selected:
                original = next(v for v in catalog["items"] if v["id"] == item["id"])
                item.update(
                    {
                        k: original[k]
                        for k in ("limits", "cost", "verification", "arguments")
                        if k in original
                    }
                )
    rows = (
        "\nCatalog: "
        + (
            "Rows follow columns in order; for columns in values_by_column, each number is a zero-based index in that column’s list. "
            "Missing trailing columns or null mean the field was not supplied. "
            if compact
            else ""
        )
        + json.dumps(
            compact_entries(entries) if compact else entries,
            ensure_ascii=False,
            separators=(",", ":"),
        )
    )
    full = "\nAUTHORITATIVE CAPABILITY CATALOG v1. " + feature_guide() + rows
    if not compact:
        return full
    if request is not None and launch_policy.policy() is None:
        # Send the guide paragraphs this request concerns; the whole guide is about half of an
        # ordinary question. The shared part and the rows come first because they repeat.
        from guduu_personal.catalog import guide_topics
        from guduu_personal.context import context_budget

        shared, specific = guide_topics.select(feature_guide(), request, judgment)
        full = (
            "\nAUTHORITATIVE CAPABILITY CATALOG v1. "
            + context_budget.fixed(shared + "\n\n" + guide_topics.NOTE)
            + rows
            + ("\nGuidance for this request:\n" + specific if specific else "")
        )
    # Last resort when the turn's system prompt exceeds its limit (production 2026-12-16:
    # a Gmail question reached 75.5k of 64k): keep every catalog row and the guidance that
    # applies to every request or to this request's services; drop the rest of the guide.
    reduced = "\nAUTHORITATIVE CAPABILITY CATALOG v1. " + reduced_guide(selected) + rows
    from guduu_personal.context import context_budget
    if context_budget.free() and len(reduced) < len(full):
        return reduced  # The guide alone would use a third of a free turn's wallet hold.
    return context_budget.fallback(full, reduced) if len(reduced) < len(full) else full


# The guide's opening paragraphs and its catalog paragraph apply to every request.
GUIDE_CORE = 2
GUIDE_CATALOG = "Use the live catalog below for this turn."
REDUCED_GUIDE_LIMIT = 6000
REDUCED_NOTE = (
    "The rest of the feature guide was left out this turn to fit the context limit. "
    "Rely on the catalog, the offered tools and capability_details; do not guess a capability "
    "or a step the supplied text does not cover."
)


def reduced_guide(selected=()):
    """The guide's general paragraphs plus those naming a service this turn has detail for."""
    paragraphs = [p for p in feature_guide().split("\n\n") if p.strip()]
    services = {name for item in selected for name in (item, item.split(".")[0])}
    kept = paragraphs[:GUIDE_CORE] + [p for p in paragraphs[GUIDE_CORE:] if p.startswith(GUIDE_CATALOG)]
    for paragraph in paragraphs[GUIDE_CORE:]:
        if paragraph in kept or not any(name in paragraph for name in services):
            continue
        if len("\n\n".join(kept + [paragraph])) + len(REDUCED_NOTE) > REDUCED_GUIDE_LIMIT:
            break
        kept.append(paragraph)
    return "\n\n".join(kept + [REDUCED_NOTE])


def query(app, actor, body):
    if (
        set(body) - {"action", "ids", "client_surface"}
        or body.get("action") != "capability_catalog"
    ):
        raise app.Rejected("INVALID_REQUEST")
    ids = body.get("ids", [])
    if (
        type(ids) is not list
        or len(ids) > 100
        or any(type(v) is not str or len(v) > 100 for v in ids)
    ):
        raise app.Rejected("INVALID_REQUEST")
    try:
        surface = native_capabilities.clean(body.get("client_surface"))
    except ValueError:
        raise app.Rejected("INVALID_CLIENT_SURFACE") from None
    with app.database() as c:
        from guduu_personal.goals import goal_notifications

        catalog = project(
            app.account(c, actor), surface, goal_notifications.runtime_status(app, c, actor)
        )
    if ids:
        known = {v["id"] for v in catalog["items"]}
        if set(ids) - known:
            if launch_policy.policy() is None:
                raise app.Rejected("CAPABILITY_NOT_FOUND", 404)
            catalog["items"].extend(launch_policy.unavailable(v) for v in ids if v not in known)
        catalog["items"] = [v for v in catalog["items"] if v["id"] in ids]
    if app.identify() != actor:
        raise app.Rejected("LOGIN_REQUIRED", 401)
    from guduu_personal.execution import action_protocol

    catalog["items"] = [action_protocol.describe(item) for item in catalog["items"]]
    catalog["execution_protocol_version"] = action_protocol.VERSION
    return {"capability_catalog": catalog}


def selected_ids(catalog, judgment):
    """Load detail for routed services; discovery never grants execution authority."""
    data = json.dumps(judgment or {}, ensure_ascii=False).casefold()
    return {
        row["id"]
        for row in catalog["items"]
        if row["id"] in data or row["id"].split(".")[0] in data
    }
