# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Global edition: registration policy and verification-code email delivery."""

from .assemble import assemble_global_edition
from .policy import GlobalIdentityPolicy
from .smtp import SmtpConfig, SmtpDelivery

__all__ = ["GlobalIdentityPolicy", "SmtpConfig", "SmtpDelivery", "assemble_global_edition"]
