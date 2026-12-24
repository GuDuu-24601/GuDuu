# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Authored for owner-delegated execution, not run as part of development."""
import unittest
from unittest.mock import Mock, patch
import time
from guduu_personal.channel import channel_reports

class ChannelReports(unittest.TestCase):
    def test_strip_only_the_current_assistant_mention(self):
        events=[{'type':'m.room.member','state_key':'@bot:x','content':{'displayname':'GuDuu'}}]
        self.assertEqual(channel_reports.request('@GuDuu 整理需求：最近7天',events,'@bot:x'),'requirements')
        self.assertIsNone(channel_reports.request('@Other 整理需求：最近7天',events,'@bot:x'))

    def test_collection_excludes_old_audience_and_bot_messages(self):
        now=int(time.time()*1000)
        events=[{'type':'m.room.member','state_key':name,'origin_server_ts':now-1000,'content':{'membership':'join','displayname':name}} for name in ('human','bot')]
        rows=[{'event_id':'old','sender':'human','origin_server_ts':now-2000}, {'event_id':'botmsg','sender':'bot','origin_server_ts':now}, {'event_id':'valid','sender':'human','origin_server_ts':now}]
        http=Mock();http.get.return_value.json.return_value={'chunk':rows}
        canonical={'event':'valid','sender':'human','text':'希望支持附件','timestamp':now,'digest':'abc'}
        with patch.object(channel_reports,'registry',return_value=[{'user_id':'bot'}]),patch.object(channel_reports.task_memory,'canonical',return_value=canonical) as read:
            report=channel_reports.collect(Mock(MATRIX='https://matrix.invalid'),http,'!room',events,'bot','整理需求：最近7天','requirements')
        self.assertEqual(read.call_count,1)
        self.assertEqual(report['records'],[canonical])
        self.assertIn('valid',report['sources'][0]['url'])

    def test_changed_source_blocks_delivery(self):
        with patch.object(channel_reports.task_memory,'canonical',return_value={'event':'e','digest':'new'}):
            with self.assertRaises(ValueError):channel_reports.recheck(Mock(),Mock(),{'room':'!r','records':[{'event':'e','digest':'old'}]})
