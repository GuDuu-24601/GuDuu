# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Static capability definitions; availability and authorization remain in the catalog."""

PROVIDERS = ("google", "x", "github", "notion", "dropbox", "slack")

SERVICES = {
    "main_chat_send": (
        "Send current text and visible current conversation to the platform main AI",
        "main_chat",
        [],
        "fresh_send_only",
        "Signed by this device when pairing is required. Pairing does not expire daily; only pending registration challenges expire after five minutes. Native clients with the pairing recovery fix keep unsent drafts and show device registration when the local signing key is missing or mismatched. A strict review switch is available in the chat menu.",
        "Additional memory, files and connector requests require separate review. Paused tasks retain their own authorization. Native v2/v3 messages carry the fixed server capability catalog, not every local navigation entry. INVALID_CLIENT_SURFACE requires an app/node compatibility check; the composer retains rejected drafts and does not automatically resend. A restored draft is not a delivery receipt.",
    ),
    "execution_diagnostics": (
        "Inspect metadata for a retained personal request",
        "main_chat",
        ["execution_trace", "context_resume", "confirm_saved_wait_draft"],
        "existing_flow",
        "Authenticated source-turn status and encrypted stage observations; never proof of goal completion",
        "Thirty-day retention and 256 events per turn. No prompts, provider credentials or external operation replay. Missing observations are not success. Explicit context_resume is restricted to retained text-only new-goal drafts with completed model receipts, an assembly rejection before reply dispatch, and unchanged authority. It retains the source turn and saved routing/plan; it never replays unknown calls. An explicit recovered attempt starts a fresh bounded pending clock while retaining source time; pre-dispatch failures require terminal trace evidence plus zero-charge released reply entries in both billing journals. Saving a confirmed single-step timer draft creates the goal on its original turn. Execution requires a separate grant.",
    ),
    "dialogue_tools": (
        (
            "Use bounded read-only reasoning tools: current_time, memory_search, "
            "memory_profile, memory_health, goal_details, "
            "goal_analysis_list/goal_analysis_read (verified saved cross-service analysis), "
            "scheduled_write_list (confirmed schedules and execution history), "
            "connector_write_list (confirmed connector write history and readback status), "
            "feature_state (current library, interests, reminders, skills and reasoning "
            "settings), idea_search, idea_details, capability_details, conversation_search, "
            "opt-in history_search/generated_file_list/generated_file_read (bounded "
            "generated library search; verified text/Markdown/CSV/JSON reads), file_list "
            "(filename search, at most 200 retained uploads, explicit partial "
            "coverage)/file_read, connector_list, connector_capabilities, connector_status, connection_status, connector_authorize, scoped connector_read, connector_search, connector_detail, connector_write (contract only) and connector_verify, explicit "
            "primary-source lookup routed before private chat enrichment; standalone private "
            "research with no task-channel routing or memory-index maintenance; reviewed "
            "public_source_search discovery with ordered public read/search actions, "
            "reviewed reads of matching annual NCEI catalogue entries, agency catalogue "
            "recovery and model selection of saved original paragraphs for multi-agency "
            "reports with passage-verified research findings on the ordinary text route and "
            "supplied/discovered HTTPS public_page_read (paired device confirmation; "
            "paragraph citations with UTC read time, multi-source coverage, HTML article "
            "reads up to 2 MiB and explicitly labelled publication dates with metadata "
            "conflicts disclosed), public feed_list/feed_details and guarded "
            "task_list/task_details"
        ),
        "main_chat",
        [],
        "owner_snapshot_read_only",
        "Validated account snapshot; live history and task source checks before each model step and delivery",
        "Ordinary replies allow four tool calls; standalone research allows ten steps including up to two searches per named publisher (four total) and four model-directed page reads; one reserved reviewed catalogue article read and a final report call; separate metering per model step; no external writes, arbitrary URLs, network commands or automatic model replay",
    ),
    "skills": (
        "Discover and use installed instruction skills",
        "skills",
        [
            "skill_search",
            "skill_install",
            "skill_auto",
            "skill_save",
            "skill_toggle",
            "skill_remove",
            "feature_card_state",
            "feature_card_apply",
        ],
        "existing_flow",
        "Pinned package provenance and enabled skill state",
        "Skills do not grant connector or OS permissions",
    ),
    "library": (
        "Manage private resources and collections",
        "resources",
        [
            "personal_library",
            "personal_library_file",
            "personal_library_collection",
            "feature_card_state",
            "feature_card_apply",
        ],
        "existing_flow",
        "Read back owner-scoped collection revision",
        "Typed confirmed collection create/rename/delete and bookmark set/remove; deleting a collection preserves original files. Requires feature_state token and exact operation. No arbitrary filesystem access",
    ),
    "goals": (
        "Track outcomes, dependency steps and evidence",
        "goals",
        [
            "personal_ideas",
            "goal_schedule",
            "goal_execution_review",
            "goal_automation",
            "goal_automation_review",
            "goal_automation_result",
            "goal_automation_retry",
            "goal_report_read",
            "goal_report_resume",
            "goal_report_accept",
        ],
        "confirmed_plan",
        "Saved steps and verified execution receipts. Check dependencies and the approved plan before automatic completion. Connector delivery requires an unambiguous receipt citing available saved sources, not failed reads",
        (
            "Use chat_contract v1 to check read-v1 availability. Startup hints never authorize writes or subscription changes. When the managed executor is active, enabled platform accounts with current AI consent can confirm read-only count plans in the original thread. Recheck the connector grant and account before execution and delivery. Sandbox and development grants do not qualify. Explicit AI verification submits only the GitHub count in one metered step. After revocation, reconnect and confirm a new plan. Never retry the stopped task. Check progress before retrying a read. Resume a saved aggregate only after rechecking permission. An interrupted read without a receipt needs explicit retry. Never replay an uncertain model call. Isolated ordinary chat tests use the same goal approval, pause, resume and verified receipt readback with simulated sources only. The private development channel supports explicitly marked simulated read plans with confirmation, progress, recovery and result lookup. Cross-service read-only plans may opt into one metered synthesis, or approve an "
            "evidence-only analysis budget (max_analysis_calls includes the final synthesis; "
            "max_parallel_analysts limits concurrent children). Verify saved child results against each assigned source before synthesis. If Notion token renewal was "
            "interrupted, reconnect from its settings and approve a new plan. Approved "
            "Notion searches and Dropbox folder listings bind the exact arguments to a "
            "one-use privacy receipt. Existing parallel grants default to three calls and "
            "two workers. An approved runtime.wait persists a node deadline (1–1800 seconds) "
            "with no model call. Stop targets the displayed execution grant even when a step "
            "finishes during review. Name the blocked goal and the manual replacement for "
            "its sole unfinished step to save a revised plan. Replans record version, reason "
            "and replaced steps; changed operations need fresh approval. Children have no "
            "write tools or separate grants. Preview validated read operations for the "
            "requested services in the originating chat before approval. Save that reviewed "
            "draft on request; execution requires a separate grant. Report references "
            "distinguish mail approvals from live merge state; authentication codes are "
            "excluded from analysis.  Source revocation blocks report access; uncertain "
            "calls require explicit continuation. Follow-ups require separate confirmation; "
            "no autonomous writes"
        ),
    ),
    "ideas": (
        "Capture, organize, edit and delete private ideas",
        "ideas",
        ["personal_ideas"],
        "conversation_or_user_action",
        "Read back the saved idea",
        "personal_ideas edit requires id, revision, text; delete requires id and revision. Both reject ideas linked to goals. delete_goal requires id and revision and removes a converted idea with its goal and follow-up state; it is refused while an execution outcome is still open. Show the proposed edit or deletion for user confirmation; never infer consent or convert speculation into a commitment",
    ),
    "goal_heartbeat": (
        "Check unfinished unpaused goals on the owner schedule, yield to foreground chat, and continue authorized steps",
        "goals",
        ["goal_heartbeat_history"],
        "existing_task_authorization",
        "Persistent check history and existing verified operation receipts",
        "No uncertain model or write replay; authorization and recovery cards remain in the originating conversation; respects paused goals and existing budgets",
    ),
    "goal_replanning": (
        "Propose a replacement plan after verified operation failure",
        "goals",
        ["goal_reasoning_settings", "goal_replan_accept"],
        "explicit_user_preference",
        "Saved proposal and explicit acceptance; execution needs a new plan grant",
        "At most one metered reasoning attempt per owner per UTC day; unknown calls never replay",
    ),
    "history_recall": (
        "Recall retained private history using semantic query expansion",
        "ai_memory",
        ["history_recall_settings"],
        "explicit_user_preference",
        "Owner source text and deletion/privacy checks before delivery",
        "Opt-in; no deleted or forgotten history, no image OCR index",
    ),
    "memory": (
        "Retrieve and manage owner memories, person and group profiles, and review expiry or possible same-field conflicts",
        "ai_memory",
        ["memory_save", "memory_toggle", "memory_delete", "memory_preferences"],
        "confirmed_device_action",
        "Saved memory revision; private memory search returns owner-scoped source conversation and turn IDs when available",
        "Current owner records take precedence over quoted claims about saved preferences. Cite the active source ID. Disabled/deleted sources are excluded; on enabled private accounts, index saving, retrieval and deletion require a paired device to review each outgoing operation",
    ),
    "interests": (
        "Collect editable interests and personalize feeds",
        "ai_personal",
        [
            "interest_tag_enabled",
            "interest_tag_feed",
            "interest_preferences",
            "interest_accept",
            "interest_reject",
            "interest_feed",
            "external_feed",
            "feature_card_state",
            "feature_card_apply",
        ],
        "existing_flow",
        "Persisted interest decision or returned feed",
        "Do not infer sensitive interests",
    ),
    "files": (
        "Generate files and verify stored artifacts",
        "resources",
        [],
        "conversation_request",
        "Read back bytes, format and digest, then review",
        "No background file generation adapter",
    ),
    "tasks": (
        "Route, inspect, pause and continue existing private tasks",
        "channels",
        [
            "private_task_route",
            "private_task_handoff",
            "task_overview",
            "task_lifecycle_status",
            "task_control",
        ],
        "existing_flow",
        "Task lifecycle and execution receipts",
        "Requires task ownership and current lifecycle checks",
    ),
    "usage": (
        "Inspect allowance, model eligibility and budget",
        "plan_usage",
        ["terminal_usage", "budget_refresh", "apple_subscription_catalog"],
        "existing_flow",
        "Read daily_claim for the balance cap and latest daily receipt, sandbox_usage for Apple sandbox membership, and weekly_usage for the active allowance and unit. Keep development tokens separate from free.available and paid credits. Weekly usage and unified billing do not enable optional model calls",
        "Read send_readiness for the current admission reason and an authoritative UTC reset only when provided. Keep the original task and draft. Refresh an expired or unaffordable quote after recovery. Only the owner may confirm a current affordable quote or cancel. Never automatically resend. Separate production gifts and purchases from sandbox funding. StoreKit offers determine available purchases. Never infer a grant from a displayed daily maximum",
    ),
    "preferences": (
        "Change AI preferences, rules and style",
        "ai_preferences",
        [
            "settings",
            "name",
            "rules_save",
            "personalization_save",
            "model_preferences",
            "model_consent",
        ],
        "confirmed_device_action",
        "Read back saved revision",
        "Paid model consent is separate",
    ),
    "reminders": (
        "Review unfinished goals and deliver private reminders",
        "goals",
        [
            "google_event_watch",
            "proactive_notice_feedback",
            "slack_events_start",
            "goal_schedule",
            "goal_delivery",
            "feature_card_state",
            "feature_card_apply",
        ],
        "confirmed_user_action",
        "Durable daily review day/timestamp from last_daily_review; Matrix event receipt separately",
        "Google mailbox and calendar watches expose change hints pending a verified incremental read. Slack saved-message alerts require stars:read, a signed event subscription and owner opt-in. Worker deployment and real phone delivery must be checked separately",
    ),
}

PLANNED_CONNECTORS = (
    "OneDrive",
    "SharePoint",
    "Box",
    "WebDAV",
    "Microsoft 365",
    "OneNote",
    "Obsidian",
    "Confluence",
    "Airtable",
    "RSS / Atom",
    "GitLab",
    "Bitbucket",
    "Linear",
    "Jira",
    "Asana",
    "Trello",
    "ClickUp",
    "Todoist",
    "Microsoft Teams",
    "Discord",
    "Telegram personal",
    "Feishu / Lark",
    "DingTalk",
    "Outlook Mail",
    "Outlook Calendar",
    "Calendly",
    "Zoom",
    "LinkedIn publishing",
    "X publishing",
    "Facebook Pages",
    "Instagram professional",
    "Threads",
    "Figma",
    "Canva",
    "Shopify",
    "Stripe connector",
    "HubSpot",
    "Salesforce",
    "QuickBooks",
    "Zendesk",
    "Intercom",
    "Zapier",
    "n8n",
    "Make",
    "Vercel",
    "Cloudflare",
    "Supabase",
    "AI standalone mailbox",
)
