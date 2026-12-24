# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Numbered steps of one reply, for tools that do something instead of only reading.

A reply that waits for the owner runs again from its saved model answers, so it asks for the
same steps in the same order. A finished step is reused; a started one is never repeated
unless its tool can prove that repeating is harmless. Every call takes its number first, and
sees only earlier steps, so a refused call is refused again when the reply is repeated.
"""
import hashlib
import json


class Steps:
    kind = ''

    def __init__(self, reads):
        self.reads, self.count = reads, 0

    def earlier(self):
        rows = (self.reads.results.get(f'{self.kind}:{n}') for n in range(1, self.count))
        return [row for row in rows if row]

    def record(self, operation, arguments):
        """(key, saved) of this step."""
        self.reads.check()
        self.count += 1
        key = f'{self.kind}:{self.count}'
        mark = hashlib.sha256(json.dumps([operation, arguments], sort_keys=True).encode()).hexdigest()
        saved = self.reads.results.get(key)
        if saved and saved['mark'] != mark:
            raise RuntimeError('TOOL_SOURCE_CHANGED')
        return key, saved or {'mark': mark}
