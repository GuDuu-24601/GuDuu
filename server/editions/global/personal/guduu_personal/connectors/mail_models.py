# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Which models may process a conversation that has read the owner's mail.

Google does not allow data from its mail permission to be stored with foundation
models. Some models keep every prompt for up to 30 days, so once a conversation has
read mail, that mail and later replies about it only go to the models below.
"""
import sqlite3
from contextlib import closing
from guduu_personal.execution import execution_trace as _trace

ERROR = 'MODEL_MAIL_RESTRICTED'
# Checked 2026-12-12 against Google Cloud's data retention and abuse monitoring pages.
# Standard Claude Opus and Sonnet keep no 30-day prompt log. These Gemini models keep no
# routine log; Google may store a prompt that its automated abuse check flags for review.
# Fable and Gemini 4 keep prompts by default.
# Add a model only after checking its provider's current terms.
MODELS = frozenset({'claude-opus-5-5', 'claude-sonnet-5-5', 'gemini-2.5-flash-lite',
                    'gemini-3.1-flash-lite', 'gemini-3.8-flash'})


def allowed(model):
    return type(model) is str and model.removeprefix('google/').split('@')[0] in MODELS


def install(c):
    c.execute('CREATE TABLE IF NOT EXISTS personal_mail_threads(actor TEXT,thread TEXT,PRIMARY KEY(actor,thread))')


def mark(c, actor, thread):
    """Record the conversation before mail is read. Disconnecting Gmail does not undo it."""
    c.execute('INSERT OR IGNORE INTO personal_mail_threads VALUES(?,?)', (actor, thread))


@_trace.timed("route_mail")
def marked(root, actor, thread):
    path = root / 'personal.sqlite3'
    if not thread or not path.is_file():
        return False
    with closing(sqlite3.connect(path, timeout=5)) as c:
        if not c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='personal_mail_threads'").fetchone():
            return False
        return bool(c.execute('SELECT 1 FROM personal_mail_threads WHERE actor=? AND thread=?', (actor, thread)).fetchone())


def requested():
    """The current message asks for mail, so the model must be suitable before anything is read."""
    import task_routing
    from guduu_personal.connectors import connector_tools
    # The routing module is also shipped to the gateway, so it stays unaware of connectors.
    return 'gmail' in connector_tools.requested(task_routing._judgment.get())


def in_receipts(receipts):
    """Saved goal evidence carries mail text into a background call with no marked thread."""
    return any(r.get('operation') == 'gmail.read' for r in receipts)


def guard(root, actor, thread, model, previous=None):
    """Checked again right before each request, in case mail was read after the model was chosen."""
    if allowed(model):
        return previous

    def check():
        if previous:
            previous()
        if marked(root, actor, thread):
            from guduu_personal.billing.weekly_usage import UsageError
            raise UsageError(ERROR)
    return check
