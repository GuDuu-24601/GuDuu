# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Feature dispatch only; authentication and revision guards remain in the route."""
from guduu_personal.domain_imports import import_module
from guduu_personal.execution import action_protocol

CONNECTORS = (
    ('x_', 'x_connection'),
    ('slack_', 'slack_connection'),
    ('dropbox_', 'dropbox_connection'),
    ('notion_', 'notion_connection'),
    ('google_', 'google_connection'),
    ('apple_subscription_', 'apple_subscriptions'),
)


def connector_handler(action):
    for prefix, module in CONNECTORS:
        if str(action).startswith(prefix):
            return import_module(module).handle
    return None


# These handlers remain responsible for exact schema, scope, consent and receipts.
FEATURE_ACTIONS = {**{name: ('feature_cards','handle') for name in ('feature_card_state','feature_card_apply')}, **{name: ('connector_writes','handle') for name in ('connector_write_prepare','connector_write_confirm','connector_write_status','connector_write_recover','connector_write_cancel','connector_write_list')}, **{name: ('scheduled_writes','handle') for name in ('gmail_schedule','gmail_schedule_cancel')}, 'capability_catalog': ('capability_catalog', 'query'),
 **{name: ('guduu_personal.search.cloud_browser_live', 'handle') for name in ('cloud_browser_view', 'cloud_browser_input')},
 'composer_suggestion': ('composer_suggestions', 'handle'),
 'cooperation_channel_check': ('cooperation_channel', 'handle'),
 'cooperation_channel_create': ('cooperation_channel', 'handle'),
 'external_feed': ('external_feed', 'handle'),
 'file_download': ('generated_files', 'download'),
 'file_edit': ('generated_files', 'edit'),
 'file_export_pdf': ('office_pdf', 'export'),
 'file_package_download': ('file_package', 'download'),
 'goal_automation': ('goal_automation', 'approve'),
 'goal_automation_result': ('goal_automation', 'result'),
 'goal_automation_retry': ('goal_automation', 'retry_read'),
 'goal_automation_review': ('goal_automation', 'review'),
 **{name: ('goal_investigation','handle') for name in ('goal_report_read','goal_report_accept','goal_report_resume')},
 'goal_delivery': ('goal_notifications', 'configure'),
 'goal_execution_review': ('goal_execution', 'review'),
 'goal_reasoning_settings': ('goal_replanning', 'configure'),
 'goal_replan_accept': ('goal_replanning', 'accept'),
 'goal_schedule': ('goal_followup', 'handle_settings'),
 'proactive_notice_feedback': ('proactive_events', 'feedback'),
 'history_recall_settings': ('history_recall', 'configure'),
 'interest_feed': ('interest_feed', 'handle'),
 'native_action_receipt': ('native_capabilities', 'action_receipt'),
 'personal_channel_directory': ('channel_identity', 'ensure'),
 'personal_channel_ensure': ('channel_identity', 'ensure'),
 'personal_ideas': ('idea_board', 'handle'),
 'personal_library_file': ('library_preview', 'read'),
 'personal_library': ('personal_library', 'read'),
 'personal_library_collection': ('library_collections', 'handle'),
 'private_chat_answer': ('guduu_personal.channel.private_chat', 'answer'),
 'private_task_handoff': ('private_task_bridge', 'handoff'),
 'reply_revision_generate': ('reply_revision_generate', 'generate'),
 'reply_revision_publish': ('reply_revision', 'publish'),
 'skill_auto': ('skill_discovery', 'handle'),
 'skill_install': ('skill_discovery', 'handle'),
 'skill_search': ('skill_discovery', 'handle'),
 'task_agent_budget': ('revision_budget', 'handle'),
 'task_agent_generate': ('task_agent_generate', 'generate'),
 'task_control': ('task_lifecycle', 'control_api'),
 'task_conversation_generate': ('task_conversation', 'generate'),
 'task_lifecycle_status': ('task_lifecycle', 'status_api'),
 'task_overview': ('cooperation_channel', 'overview')}

def feature_handler(action):
    if type(action) is not str:
        return None
    registered = action_protocol.resolve(action)
    if registered is not None:return registered
    target = FEATURE_ACTIONS.get(action)
    return getattr(import_module(target[0]), target[1]) if target else None


# Resolved only after the route's owner-bound GitHub renewal boundary.
SESSION_PREFIXES = (
    ('room_memory_', 'room_memory'),
    ('mcp_', 'mcp_connections'),
    ('connections_', 'connection_access'),
    ('terminal_upload_', 'terminal_upload'),
)
SESSION_ACTIONS = {
    **{name: ('terminal_options', 'handle') for name in
       ('terminal_options', 'terminal_usage', 'model_addon_status', 'model_addon_checkout')},
    **{name: ('local_coding', 'budget') for name in
       ('local_coding_budget_status', 'local_coding_budget_refresh', 'local_coding_budget_confirm')},
}


def session_handler(action, *, include_room_memory=True):
    if type(action) is not str:
        return None
    for prefix, module in SESSION_PREFIXES:
        if module == 'room_memory' and not include_room_memory:
            continue
        if action.startswith(prefix):
            return import_module(module).handle
    target = SESSION_ACTIONS.get(action)
    return getattr(import_module(target[0]), target[1]) if target else None
