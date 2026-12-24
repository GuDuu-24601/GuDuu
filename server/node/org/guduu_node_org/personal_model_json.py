# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Complete personal model JSON envelopes; never extract JSON from mixed prose."""
import re
from .workspace_task_review import _decode


def decode(raw, *, max_bytes=60000):
    if type(raw) is not str or len(raw.encode('utf-8')) > max_bytes:
        raise ValueError()
    fenced = re.fullmatch(r'```(?:json)?[ \t]*\r?\n([\s\S]*?)\r?\n```', raw.strip(), re.IGNORECASE)
    return _decode(fenced[1] if fenced else raw, max_bytes=max_bytes)
