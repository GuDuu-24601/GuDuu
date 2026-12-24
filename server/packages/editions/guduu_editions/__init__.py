# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""GuDuu edition interfaces and assembly.

The core depends only on interfaces defined here; editions provide region-, policy-, and provider-specific implementations.
See `docs/EDITIONS.md` in the repository.
"""

from .assembly import CapabilityNotConfigured, EditionAssembly, EditionError
from .interfaces import (
    AnchorReceipt,
    Capability,
    ChargeRequest,
    ChargeResult,
    ContentModeration,
    DataResidency,
    HumanVerification,
    IdentityPolicy,
    LedgerAnchor,
    Message,
    MessageDelivery,
    ModelProvider,
    ModerationRequest,
    ModerationVerdict,
    PaymentGateway,
    RefundResult,
    RegistrationRequirements,
    ToolCall,
    ToolSpec,
    TurnResult,
)

__all__ = [
    "AnchorReceipt",
    "Capability",
    "CapabilityNotConfigured",
    "ChargeRequest",
    "ChargeResult",
    "ContentModeration",
    "DataResidency",
    "EditionAssembly",
    "EditionError",
    "HumanVerification",
    "IdentityPolicy",
    "LedgerAnchor",
    "Message",
    "MessageDelivery",
    "ModelProvider",
    "ModerationRequest",
    "ModerationVerdict",
    "PaymentGateway",
    "RefundResult",
    "RegistrationRequirements",
    "ToolCall",
    "ToolSpec",
    "TurnResult",
]
