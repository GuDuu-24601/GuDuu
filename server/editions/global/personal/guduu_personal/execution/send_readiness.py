# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Explain existing send admission without granting permission or retrying work."""

def project(*, can_send, enabled, compatible, configured, memory_limited,
            allowed, daily_limited, free_service_limited, active, turns, now):
    reason = 'ready'
    recovery = 'none'
    reset_at = None
    # Explain in-flight work before allowance so recovery does not suggest a new send.
    if not can_send:
        if not enabled:
            reason, recovery = 'account_disabled', 'review_settings'
        elif not compatible:
            reason, recovery = 'conversation_changed', 'review_conversation'
        elif not configured:
            reason, recovery = 'service_not_configured', 'review_settings'
        elif active:
            reason, recovery = 'task_running', 'read_original_task'
        elif any(t['status'] == 'privacy_paused' for t in turns):
            reason, recovery = 'privacy_review_required', 'review_original_task'
        elif any(t['status'] == 'budget_paused' for t in turns):
            reason, recovery = 'task_budget_paused', 'review_original_task'
        elif memory_limited:
            reason, recovery = 'memory_daily_limit', 'refresh_after_reset'
            reset_at = int(now // 86400 + 1) * 86400
        elif not allowed:
            if daily_limited:
                reason, recovery = 'daily_turn_limit', 'refresh_after_reset'
                reset_at = int(now // 86400 + 1) * 86400
            elif free_service_limited:
                reason, recovery = 'free_service_unavailable', 'review_usage'
            else:
                reason, recovery = 'allowance_unavailable', 'review_usage'
        elif len(turns) >= 40:
            reason, recovery = 'conversation_limit', 'review_conversation'
        else:
            reason, recovery = 'not_ready', 'refresh_state'
    return {'version': 1, 'can_send': bool(can_send), 'reason': reason,
            'recovery': recovery, 'reset_at': reset_at,
            'reset_timezone': 'UTC' if reset_at else None,
            'automatic_retry': False}
