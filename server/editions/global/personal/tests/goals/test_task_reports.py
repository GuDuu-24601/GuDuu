# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Read-only task adapter cases. Execution requires owner delegation."""
import unittest
from unittest.mock import Mock, patch
from guduu_personal.goals import task_reports

class TaskReports(unittest.TestCase):
    def test_failure_never_becomes_completed(self):
        app=Mock(ORIGIN='https://app.example')
        response=Mock(status_code=403)
        client=Mock();client.stream.return_value.__enter__=Mock(return_value=response);client.stream.return_value.__exit__=Mock(return_value=False)
        with patch.object(task_reports.httpx,'Client') as cls:
            cls.return_value.__enter__.return_value=client
            self.assertEqual(task_reports.execution(app,'!room'),{'state':'unavailable'})
        args,kwargs=client.stream.call_args
        self.assertEqual(args,('GET','https://app.example/organizations/api/v1/workspace/channel-ai'))
        self.assertEqual(kwargs['params'],{'room_id':'!room','channel':'!room'})
        client.post.assert_not_called()
