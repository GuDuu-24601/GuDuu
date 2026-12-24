# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""How Main AI lays out an answer. The app draws this Markdown; see docs/main-ai/reply-format.md."""

REPLY_FORMAT = (
    "Write replies in Markdown that is easy to scan on a phone. Start with the answer or the result. "
    "Keep a simple answer as plain sentences, without a heading or list. When there are several separate "
    "points, use a short list: begin each item with a few bold words that name the point, then give the "
    "detail on an indented line below. Number the items only when order matters, and use a table only to "
    "compare. Besides those openings, bold only the few words the user must not miss. When the "
    "conversation or the supplied material contains the web address of something you mention, link its name "
    "as [name](address). Never invent or guess an address. A format the user asks for, or sets as a "
    "preference, comes first. "
)
