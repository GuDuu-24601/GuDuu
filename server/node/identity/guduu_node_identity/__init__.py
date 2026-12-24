# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""GuDuu Identity: the node OIDC provider and the sole upstream identity source for MAS."""

from .schema import install_schema, validate_schema
from .service import IdentityError, IdentityService
from .settings import IdentitySettings, SettingsError
from .web import create_app

__all__ = [
    "IdentityError",
    "IdentityService",
    "IdentitySettings",
    "SettingsError",
    "create_app",
    "install_schema",
    "validate_schema",
]
