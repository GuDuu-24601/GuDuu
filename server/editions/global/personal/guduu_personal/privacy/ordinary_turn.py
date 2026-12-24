# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""The user's own main-chat turn authorizes its routine platform steps.

Owner decision (2026-12-10): asking an ordinary question must not raise a
privacy card for every background step. While a foreground main-chat turn is
running, these requests skip the per-request review:

* plain-text model calls to the approved GuDuu personal-dialogue endpoint
  (for example the conversation judgment), and
* recall and retain on the owner's own memory bank.

They go to GuDuu's own services without the local gateway's redaction. Everything
else keeps its review: web search and public pages, media and attachments,
connector writes, memory deletion, other endpoints, and background work.
"""

PLAIN_KEYS = {'model', 'messages', 'max_tokens', 'stream'}
ROLES = {'system', 'user', 'assistant'}


def _turn():
    """(actor, turn) of the foreground main-chat turn, or None.

    The chat route opens the execution trace for exactly the user's own turn,
    after the task budget context and before judgment, memory and generation,
    and closes it in the same ``finally``. The route itself is frozen against
    its reviewed baseline, so the turn is identified from that scope.
    """
    from guduu_personal.execution import execution_trace
    scope = execution_trace._scope.get()
    return None if scope is None else (scope[1], scope[2])


def active(actor=None):
    """The turn is active in this task context, optionally for ``actor`` only."""
    from guduu_personal.billing import task_budget
    turn = _turn()
    context = task_budget._context.get()
    if turn is None or context is None or task_budget.background_scope.get():
        return False
    if context[1] != turn[0] or context[2] != turn[1]:
        return False
    return actor is None or actor == turn[0]


def _platform_url(url):
    from platform_endpoint import approved_endpoint
    url = str(url)
    return url.endswith('/chat/completions') and approved_endpoint(url.removesuffix('/chat/completions'))


def covers(url, payload):
    """A plain-text model call to the platform dialogue endpoint inside the turn."""
    if not active() or not _platform_url(url) or type(payload) is not dict:
        return False
    from guduu_personal.channel import main_chat_send
    from guduu_personal.goals import goal_evidence_transport
    from guduu_personal.goals import routines
    # The main answer, goal evidence and routine runs keep their gateway-redacted send paths.
    if main_chat_send.matches(url, payload) or goal_evidence_transport.authority(url, payload) or routines.authority(url, payload):
        return False
    if set(payload) - PLAIN_KEYS or not {'model', 'messages'} <= set(payload) or payload.get('stream') not in (None, False):
        return False
    messages = payload['messages']
    return (type(messages) is list and bool(messages)
            and all(type(m) is dict and set(m) == {'role', 'content'} and m['role'] in ROLES
                    and type(m['content']) is str for m in messages))


def covers_memory(actor, operation):
    """Recall and retain on the owner's memory bank inside the turn; never delete."""
    return operation in ('recall', 'retain') and active(actor)
