# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Opt-in node operations email. Never includes identities, tokens or raw exceptions."""
from email.message import EmailMessage
from email.utils import formataddr
import re
import smtplib
import ssl

from .smtp import SmtpConfig, _ADDR_RE


class AlertRejected(RuntimeError):
    """Submission definitely did not succeed; a bounded retry is safe."""


class SmtpNodeAlerts:
    def __init__(self, config: SmtpConfig, recipient: str):
        if (not isinstance(recipient, str) or not _ADDR_RE.fullmatch(recipient) or
                any(c in recipient for c in ',;()[]\\"')):
            raise ValueError('One explicit operations email address is required')
        self.config, self.recipient = config, recipient

    def send(self, event_id, node, check, phase, occurred_at):
        if (not re.fullmatch(r'[a-f0-9]{32}', event_id) or phase not in ('alert', 'recovery') or
                any(not isinstance(x, str) or not 1 <= len(x) <= 100 or any(ord(c) < 32 for c in x)
                    for x in (node, check)) or type(occurred_at) is not int):
            raise ValueError('Invalid node notice')
        c = self.config
        message = EmailMessage()
        label = '故障告警 / Alert' if phase == 'alert' else '已恢復 / Recovered'
        message['Subject'] = f'GuDuu {node} — {label}'
        message['From'] = formataddr((c.sender_name, c.sender))
        message['To'] = self.recipient
        message['Message-ID'] = f'<guduu-node-{event_id}@{c.sender.split("@", 1)[1]}>'
        message.set_content(f'GuDuu 節點運維通知 / Node operations\n\n節點 / Node: {node}\n'
                            f'檢查 / Check: {check}\n狀態 / State: {label}\n'
                            f'事件 / Event: {event_id}\nUTC Unix time: {occurred_at}\n\n'
                            '請在節點運維頁面核對詳情。郵件不包含用戶資料或憑證。\n'
                            'Review the node operations page. No user data or credentials are included.\n')
        submitted = False
        smtp = None
        try:
            context = ssl.create_default_context()
            if c.security == 'ssl':
                smtp = smtplib.SMTP_SSL(c.host, c.port, timeout=15, context=context)
            else:
                smtp = smtplib.SMTP(c.host, c.port, timeout=15)
                smtp.starttls(context=context)
            smtp.login(c.username, c.password)
            submitted = True
            smtp.send_message(message)
        except (smtplib.SMTPRecipientsRefused, smtplib.SMTPSenderRefused, smtplib.SMTPDataError):
            raise AlertRejected('Mail server rejected notice') from None
        except Exception:
            if not submitted:
                raise AlertRejected('Notice not submitted') from None
            raise RuntimeError('Notice submission result unknown') from None
        finally:
            # QUIT failure after DATA acceptance must not turn an accepted notice into a retry.
            if smtp is not None:
                try:
                    smtp.close()
                except Exception:
                    pass
