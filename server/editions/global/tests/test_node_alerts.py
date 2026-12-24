# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
from unittest.mock import patch
import smtplib
import pytest

from guduu_edition_global.node_alerts import SmtpNodeAlerts, AlertRejected
from guduu_edition_global.smtp import SmtpConfig

CONFIG = SmtpConfig('smtp.example.test', 465, 'ssl', 'operations', 'private', 'ops@example.test')
NOTICE = ('a' * 32, 'test-node', 'worker', 'alert', 1000)


def test_stable_message_id_and_no_credentials_in_mail():
    with patch('smtplib.SMTP_SSL') as smtp:
        SmtpNodeAlerts(CONFIG, 'operator@example.test').send(*NOTICE)
    message = smtp.return_value.send_message.call_args.args[0]
    assert message['To'] == 'operator@example.test'
    assert message['Message-ID'] == '<guduu-node-' + 'a' * 32 + '@example.test>'
    assert 'private' not in message.as_string()
    smtp.return_value.close.assert_called_once()


def test_connection_failure_and_explicit_rejection_are_retryable():
    for phase in ('connect', 'data'):
        with patch('smtplib.SMTP_SSL') as smtp:
            if phase == 'connect': smtp.side_effect = OSError('private diagnostic')
            else: smtp.return_value.send_message.side_effect = smtplib.SMTPDataError(550, b'refused')
            with pytest.raises(AlertRejected): SmtpNodeAlerts(CONFIG, 'operator@example.test').send(*NOTICE)


def test_timeout_after_submission_is_unknown_not_retryable():
    with patch('smtplib.SMTP_SSL') as smtp:
        smtp.return_value.send_message.side_effect = TimeoutError('private diagnostic')
        with pytest.raises(RuntimeError, match='unknown') as error:
            SmtpNodeAlerts(CONFIG, 'operator@example.test').send(*NOTICE)
        assert not isinstance(error.value, AlertRejected)


def test_header_injection_and_multiple_recipients_rejected():
    for recipient in ('x@example.test\nBcc:y@example.test', 'x@example.test,y@example.test', 'one,two@example.test'):
        with pytest.raises(ValueError): SmtpNodeAlerts(CONFIG, recipient)
