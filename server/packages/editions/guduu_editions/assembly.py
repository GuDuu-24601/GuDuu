# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Edition assembly: explicitly assemble once at node startup, then keep it immutable."""

from __future__ import annotations

import re
from types import MappingProxyType
from typing import Any, FrozenSet, Mapping

from .interfaces import PROTOCOLS, Capability

_EDITION_ID_RE = re.compile(r"^[a-z][a-z0-9_-]{1,31}$")


class EditionError(RuntimeError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


class CapabilityNotConfigured(EditionError):
    def __init__(self, capability: Capability) -> None:
        super().__init__(
            "EDITION_CAPABILITY_NOT_CONFIGURED",
            f"版本包未配置能力：{capability.value}",
        )
        self.capability = capability


class EditionAssembly:
    """An edition assembled once. Unconfigured capabilities fail closed when used, without fallback to another implementation."""

    __slots__ = ("_edition_id", "_implementations")

    def __init__(self, edition_id: str, implementations: Mapping[Capability, Any]) -> None:
        if not isinstance(edition_id, str) or not _EDITION_ID_RE.fullmatch(edition_id):
            raise EditionError("EDITION_ID_INVALID", "版本包標識不合法")
        checked = {}
        for capability, implementation in implementations.items():
            if not isinstance(capability, Capability):
                raise EditionError("EDITION_CAPABILITY_UNKNOWN", f"未知能力：{capability!r}")
            if implementation is None:
                raise EditionError(
                    "EDITION_IMPLEMENTATION_MISSING",
                    f"能力 {capability.value} 的實現為空；未配置的能力應直接省略",
                )
            if not isinstance(implementation, PROTOCOLS[capability]):
                raise EditionError(
                    "EDITION_IMPLEMENTATION_MISMATCH",
                    f"實現不滿足能力 {capability.value} 的接口",
                )
            checked[capability] = implementation
        self._edition_id = edition_id
        self._implementations = MappingProxyType(checked)

    @property
    def edition_id(self) -> str:
        return self._edition_id

    def configured(self) -> FrozenSet[Capability]:
        return frozenset(self._implementations)

    def has(self, capability: Capability) -> bool:
        return capability in self._implementations

    def require(self, capability: Capability) -> Any:
        try:
            return self._implementations[capability]
        except KeyError:
            raise CapabilityNotConfigured(capability) from None

    def __setattr__(self, name: str, value: Any) -> None:
        if hasattr(self, "_implementations"):
            raise EditionError("EDITION_IMMUTABLE", "版本包裝配後不可修改")
        object.__setattr__(self, name, value)
