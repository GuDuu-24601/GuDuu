# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Assemble the global edition from operator configuration. Only explicitly provided capabilities are assembled; omitted capabilities remain unconfigured and fail closed."""

from __future__ import annotations

from typing import Any, Dict, Optional

from guduu_editions import Capability, EditionAssembly

from .policy import GlobalIdentityPolicy
from .smtp import SmtpConfig, SmtpDelivery, ReloadingSmtpDelivery


def assemble_global_edition(
    *,
    smtp_config_path: Optional[str] = None,
    oem_smtp_config_path: Optional[str] = None,
    message_delivery: Any = None,
    mail_relay_config_path: Optional[str] = None,
    allow_trusted_node_login: bool = False,
) -> EditionAssembly:
    """`message_delivery` permits explicit alternative delivery injection in development only; production uses explicit SMTP or the node-scoped platform mail relay.

    When `oem_smtp_config_path` exists (OEM direct SMTP exported by cloud-agent),
    it overrides the platform SMTP file for verification mail branding/delivery.
    """
    if mail_relay_config_path and (smtp_config_path or message_delivery is not None):
        raise ValueError("Mail relay must be explicitly exclusive")
    if (smtp_config_path or oem_smtp_config_path) and message_delivery is not None:
        raise ValueError("只能提供一種驗證碼投遞方式")
    implementations: Dict[Capability, Any] = {Capability.IDENTITY_POLICY: GlobalIdentityPolicy(allow_trusted_node_login=allow_trusted_node_login)}
    if mail_relay_config_path:
        from .relay_mail import RelayMailDelivery
        relay = RelayMailDelivery(mail_relay_config_path)
        implementations[Capability.MESSAGE_DELIVERY] = (ReloadingSmtpDelivery(oem_smtp_config_path, fallback_delivery=relay)
            if oem_smtp_config_path else relay)
    elif oem_smtp_config_path:
        implementations[Capability.MESSAGE_DELIVERY] = ReloadingSmtpDelivery(oem_smtp_config_path, smtp_config_path)
    elif smtp_config_path:
        implementations[Capability.MESSAGE_DELIVERY] = SmtpDelivery(SmtpConfig.from_file(smtp_config_path))
    elif message_delivery is not None:
        implementations[Capability.MESSAGE_DELIVERY] = message_delivery
    return EditionAssembly("global", implementations)
