# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Identity document: an address is only an identifier; subject type, control relationships, and custody mode are recorded here."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Literal, Optional

from .address import is_account_address

Kind = Literal["person", "ai", "robot", "device", "org"]
KINDS = frozenset({"person", "ai", "robot", "device", "org"})
CONTROLLED_KINDS = frozenset({"ai", "robot", "device"})
CUSTODY = frozenset({"self", "node"})

_SERVER_NAME_RE = re.compile(r"^[a-z0-9]([a-z0-9.-]{0,251}[a-z0-9])?(:[0-9]{1,5})?$")


class DocumentError(ValueError):
    pass


@dataclass(frozen=True)
class IdentityDocument:
    address: str
    kind: Kind
    custody: str
    issuer: str
    display_name: str = ""
    controller: Optional[str] = None

    def __post_init__(self) -> None:
        if not is_account_address(self.address):
            raise DocumentError("地址不合法")
        if self.kind not in KINDS:
            raise DocumentError("主體類型不合法")
        if self.custody not in CUSTODY:
            raise DocumentError("托管方式不合法")
        if not _SERVER_NAME_RE.fullmatch(self.issuer or ""):
            raise DocumentError("簽發節點名不合法")
        if len(self.display_name) > 64 or any(ord(c) < 32 for c in self.display_name):
            raise DocumentError("顯示名不合法")
        if self.controller is not None:
            if not is_account_address(self.controller):
                raise DocumentError("控制方地址不合法")
            if self.controller == self.address:
                raise DocumentError("控制方不能是自身")
        if self.kind in CONTROLLED_KINDS and self.controller is None:
            raise DocumentError("AI、機器人、設備必須有控制方")
