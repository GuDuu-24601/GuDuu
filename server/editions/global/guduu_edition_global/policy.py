# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Global registration policy: email registration, without phone-number or legal-name requirements; node-managed keys by default."""

from __future__ import annotations

from typing import FrozenSet

from guduu_editions import RegistrationRequirements

DEFAULT_LOGIN_FACTORS: FrozenSet[str] = frozenset({"email_code"})


class GlobalIdentityPolicy:
    def __init__(self, login_factors: FrozenSet[str] = DEFAULT_LOGIN_FACTORS, *, allow_trusted_node_login: bool = False) -> None:
        self._requirements = RegistrationRequirements(
            require_email=True,
            require_phone=False,
            require_real_name=False,
            login_factors=frozenset(login_factors),  # type: ignore[arg-type]
            default_custody="node",
            allow_trusted_node_login=allow_trusted_node_login,
        )

    def registration_requirements(self) -> RegistrationRequirements:
        return self._requirements
