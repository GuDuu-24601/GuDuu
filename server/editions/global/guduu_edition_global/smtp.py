# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""SMTP verification-code delivery. Configuration, including passwords, is read only from an operator-injected JSON file."""

from __future__ import annotations

import json
import os
import re
import smtplib
import ssl
from dataclasses import dataclass, field
from email.message import EmailMessage
from email.utils import formataddr, make_msgid

from guduu_editions.files import read_operator_file

_HOST_RE = re.compile(r"^[A-Za-z0-9.-]{1,253}$")
_ADDR_RE = re.compile(r"^[^@\s<>]{1,64}@[^@\s<>]+\.[^@\s<>]+$")
_TIMEOUT_SECONDS = 15


class SmtpConfigError(RuntimeError):
    pass


@dataclass(frozen=True)
class SmtpConfig:
    host: str
    port: int
    security: str  # "ssl" | "starttls"
    username: str
    password: str = field(repr=False)
    sender: str
    sender_name: str = "GuDuu"

    def __post_init__(self) -> None:
        if not _HOST_RE.fullmatch(self.host):
            raise SmtpConfigError("Invalid SMTP host name")
        if not 1 <= self.port <= 65535:
            raise SmtpConfigError("Invalid SMTP port")
        if self.security not in ("ssl", "starttls"):
            raise SmtpConfigError("SMTP security must be ssl or starttls; plain text is not allowed")
        if not _ADDR_RE.fullmatch(self.sender):
            raise SmtpConfigError("Invalid sender address")
        if any(c in self.sender_name for c in "\r\n"):
            raise SmtpConfigError("Invalid sender name")

    @classmethod
    def from_file(cls, path: str) -> "SmtpConfig":
        try:
            data = json.loads(read_operator_file(path).decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            raise SmtpConfigError("The SMTP file is not valid UTF-8 JSON") from None
        allowed = {"host", "port", "security", "username", "password", "sender", "sender_name"}
        if not isinstance(data, dict) or set(data) - allowed:
            raise SmtpConfigError("The SMTP file has an unknown field")
        try:
            return cls(**data)
        except TypeError:
            raise SmtpConfigError("The SMTP file is missing a field (host, port, security, username, password, sender, sender_name)") from None

    @classmethod
    def from_oem_email(cls, email: dict) -> "SmtpConfig":
        """Build SMTP from `system_config.email` (direct mode only)."""
        if not isinstance(email, dict) or email.get("connection_mode") != "direct":
            raise SmtpConfigError("OEM email is not direct SMTP")
        password = email.get("password")
        if not isinstance(password, str) or not password:
            raise SmtpConfigError("OEM direct SMTP requires password")
        host = email.get("host")
        user = email.get("user") or email.get("from_address") or ""
        sender = email.get("from_address") or user
        security = email.get("security") or "ssl"
        if security == "none":
            raise SmtpConfigError("SMTP security must be ssl or starttls; plain text is not allowed")
        try:
            port = int(email.get("port") or 465)
        except (TypeError, ValueError):
            raise SmtpConfigError("Invalid SMTP port") from None
        name = email.get("from_name") or "GuDuu"
        if not isinstance(host, str) or not isinstance(user, str) or not isinstance(sender, str):
            raise SmtpConfigError("OEM SMTP fields invalid")
        if not isinstance(name, str):
            raise SmtpConfigError("Invalid sender name")
        return cls(
            host=host.strip(), port=port, security=security,
            username=user.strip(), password=password, sender=sender.strip(),
            sender_name=name.strip() or "GuDuu",
        )


_PURPOSE_TEXT = {"login": ("登入驗證碼", "sign-in code")}


def build_message(config: SmtpConfig, to: str, code: str, purpose: str) -> EmailMessage:
    brand = (config.sender_name or "GuDuu").strip() or "GuDuu"
    zh, en = _PURPOSE_TEXT.get(purpose, ("驗證碼", "verification code"))
    message = EmailMessage()
    message["Subject"] = f"{brand} {zh} {code} / {brand} {en}"
    message["From"] = formataddr((brand, config.sender))
    message["To"] = to
    message["Message-ID"] = make_msgid(domain=config.sender.split("@", 1)[1])
    message.set_content(
        f"你的 {brand} {zh}：{code}\n10 分鐘內有效。若不是你本人操作，請忽略此郵件。\n\n"
        f"Your {brand} {en}: {code}\nIt expires in 10 minutes. If you did not request it, ignore this email.\n"
    )
    return message


class SmtpDelivery:
    def __init__(self, config: SmtpConfig) -> None:
        self._config = config

    def send_verification(self, channel: str, to: str, code: str, purpose: str) -> None:
        if channel != "email":
            raise RuntimeError("SMTP delivery only sends email")
        message = build_message(self._config, to, code, purpose)
        context = ssl.create_default_context()
        c = self._config
        if c.security == "ssl":
            with smtplib.SMTP_SSL(c.host, c.port, timeout=_TIMEOUT_SECONDS, context=context) as smtp:
                smtp.login(c.username, c.password)
                smtp.send_message(message)
        else:
            with smtplib.SMTP(c.host, c.port, timeout=_TIMEOUT_SECONDS) as smtp:
                smtp.starttls(context=context)
                smtp.login(c.username, c.password)
                smtp.send_message(message)


class ReloadingSmtpDelivery:
    """Resolve the current OEM override for each new send; never retry a send."""

    def __init__(self, oem_path: str, fallback_path: str | None = None, *, fallback_delivery=None):
        if fallback_path and fallback_delivery is not None:
            raise ValueError('Only one fallback delivery is allowed')
        self._fallback_delivery = fallback_delivery
        self._oem_path = oem_path
        self._fallback_path = fallback_path

    def send_verification(self, channel: str, to: str, code: str, purpose: str) -> None:
        try:
            os.lstat(self._oem_path)
        except FileNotFoundError:
            if self._fallback_delivery is not None:
                return self._fallback_delivery.send_verification(channel, to, code, purpose)
            if not self._fallback_path:
                raise SmtpConfigError("SMTP delivery is not configured") from None
            config = SmtpConfig.from_file(self._fallback_path)
        else:
            config = SmtpConfig.from_file(self._oem_path)
        SmtpDelivery(config).send_verification(channel, to, code, purpose)
