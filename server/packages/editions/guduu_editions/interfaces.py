# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Edition interfaces: the core depends only on these types; editions supply provider-specific implementations.

Only the standard library is allowed here; provider SDKs belong in edition implementations, never in this module.
"""

from __future__ import annotations

import enum
from dataclasses import dataclass, field
from typing import Any, Dict, FrozenSet, List, Literal, Protocol, Sequence, runtime_checkable


class Capability(str, enum.Enum):
    IDENTITY_POLICY = "identity_policy"
    MODEL_PROVIDER = "model_provider"
    PAYMENT_GATEWAY = "payment_gateway"
    MESSAGE_DELIVERY = "message_delivery"
    HUMAN_VERIFICATION = "human_verification"
    CONTENT_MODERATION = "content_moderation"
    DATA_RESIDENCY = "data_residency"
    LEDGER_ANCHOR = "ledger_anchor"


# ── Identity policy ─────────────────────────────────────────────────────────

Custody = Literal["self", "node"]
LoginFactor = Literal["passkey", "email_code", "sms_code", "wallet_signature", "password"]


@dataclass(frozen=True)
class RegistrationRequirements:
    """Conditions required at registration, supplied by the edition according to regional policy."""

    require_email: bool
    require_phone: bool
    require_real_name: bool
    login_factors: FrozenSet[LoginFactor]
    default_custody: Custody
    # Explicit alternate admission path; does not import or bind a remote email.
    allow_trusted_node_login: bool = False


@runtime_checkable
class IdentityPolicy(Protocol):
    def registration_requirements(self) -> RegistrationRequirements: ...


# ── Models ────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class ToolSpec:
    name: str
    description: str
    parameters: Dict[str, Any]


@dataclass(frozen=True)
class ToolCall:
    id: str
    name: str
    arguments: Dict[str, Any]


@dataclass(frozen=True)
class Message:
    role: Literal["system", "user", "assistant", "tool"]
    content: str = ""
    tool_calls: Sequence[ToolCall] = ()
    tool_call_id: str = ""


@dataclass(frozen=True)
class TurnResult:
    text: str = ""
    tool_calls: List[ToolCall] = field(default_factory=list)
    output_tokens: int = 0


@runtime_checkable
class ModelProvider(Protocol):
    provider_id: str

    def complete_with_tools(self, messages: Sequence[Message], tools: Sequence[ToolSpec]) -> TurnResult: ...


# ── Payments ────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class ChargeRequest:
    idempotency_key: str
    payer: str
    amount_minor: int
    currency: str
    description: str


@dataclass(frozen=True)
class ChargeResult:
    charge_id: str
    status: Literal["succeeded", "pending", "failed"]


@dataclass(frozen=True)
class RefundResult:
    refund_id: str
    status: Literal["succeeded", "pending", "failed"]


@runtime_checkable
class PaymentGateway(Protocol):
    def create_charge(self, request: ChargeRequest) -> ChargeResult: ...

    def refund(self, charge_id: str, amount_minor: int, idempotency_key: str) -> RefundResult: ...


# ── Verification-code delivery ───────────────────────────────────────────────────────


@runtime_checkable
class MessageDelivery(Protocol):
    def send_verification(
        self, channel: Literal["email", "sms"], to: str, code: str, purpose: str
    ) -> None: ...


# ── Human verification ────────────────────────────────────────────────────────


@runtime_checkable
class HumanVerification(Protocol):
    def verify(self, token: str, client_ip: str) -> bool: ...


# ── Content moderation ────────────────────────────────────────────────────────


@dataclass(frozen=True)
class ModerationRequest:
    subject: str
    content_type: Literal["text", "image", "video", "audio", "file"]
    content_digest: str
    text: str = ""


@dataclass(frozen=True)
class ModerationVerdict:
    decision: Literal["allow", "block", "review"]
    reason_code: str = ""


@runtime_checkable
class ContentModeration(Protocol):
    def review(self, request: ModerationRequest) -> ModerationVerdict: ...


# ── Data residency ────────────────────────────────────────────────────────


@runtime_checkable
class DataResidency(Protocol):
    region: str

    def allows_transfer(self, data_class: str, destination_region: str) -> bool: ...

    def allows_federation(self, remote_server_name: str) -> bool: ...


# ── Evidence anchoring ────────────────────────────────────────────────────────


@dataclass(frozen=True)
class AnchorReceipt:
    batch_id: str
    digest_hex: str
    locator: str


@runtime_checkable
class LedgerAnchor(Protocol):
    """Anchor a batch of digests in an external evidence system. The core is agnostic to whether it is a chain, notarization service, or database."""

    def anchor(self, batch_id: str, digest_hex: str) -> AnchorReceipt: ...


PROTOCOLS: Dict[Capability, type] = {
    Capability.IDENTITY_POLICY: IdentityPolicy,
    Capability.MODEL_PROVIDER: ModelProvider,
    Capability.PAYMENT_GATEWAY: PaymentGateway,
    Capability.MESSAGE_DELIVERY: MessageDelivery,
    Capability.HUMAN_VERIFICATION: HumanVerification,
    Capability.CONTENT_MODERATION: ContentModeration,
    Capability.DATA_RESIDENCY: DataResidency,
    Capability.LEDGER_ANCHOR: LedgerAnchor,
}
