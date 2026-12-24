# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Route an owner's explicitly marked task message away from the chat-only worker.

This hint cannot execute anything. The task API independently authenticates the
human, channel membership, plan digest, model permissions and each continuation.
Unknown outcomes are never replayed by this worker.
"""


def dispatched_task(event, owner, robot):
    content = event.get('content', {})
    hint = content.get('co.guduu.personal_task_dispatch.v1')
    return (event.get('sender') == owner and content.get('msgtype') == 'm.text'
            and type(hint) is dict and hint.get('version') == 1
            and hint.get('target') == robot and type(hint.get('text')) is str
            and 0 < len(hint['text']) <= 4000)
