# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Per-request facts shared with settlement even when generation raises."""


class GenerationContext:
    __slots__ = ("association_candidates", "current_goals", "current_ideas")

    def __init__(self, association_candidates):
        self.association_candidates = association_candidates

    def __getattr__(self, name):
        if name in self.__slots__:
            raise UnboundLocalError(
                f"cannot access local variable '{name}' where it is not associated with a value"
            )
        raise AttributeError(name)
