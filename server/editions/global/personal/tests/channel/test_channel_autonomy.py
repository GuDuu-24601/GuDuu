# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Authored for owner-delegated execution. Not a real-account or model acceptance."""
import json
import sqlite3
import time
import unittest
from unittest.mock import patch
from guduu_personal.channel import channel_autonomy as auto


class Participation(unittest.TestCase):
    def setUp(self):
        self.events=[
            {'type':'m.room.create','state_key':'','sender':'owner','content':{'co.guduu.kind':'personal'}},
            {'type':'m.room.power_levels','state_key':'','event_id':'$power','content':{'users':{'owner':100}}},
            {'type':'m.room.member','state_key':'owner','event_id':'$owner','content':{'membership':'join'}},
            {'type':'m.room.member','state_key':'robot','event_id':'$robot','content':{'membership':'join'}},
            {'type':auto.STATE,'state_key':'','event_id':'$enabled','sender':'owner','origin_server_ts':1,'content':{'version':1,'enabled':True}}]

    def test_default_off_and_owner_only(self):
        self.assertIsNone(auto.policy(self.events[:-1],'owner','robot'))
        self.events[-1]['sender']='member'
        self.assertIsNone(auto.policy(self.events,'owner','robot'))
        self.events[-1]['sender']='owner';self.events[1]['content']['users']['owner']=0
        self.assertIsNone(auto.policy(self.events,'owner','robot'))

    def test_disabling_or_reenabling_invalidates_inflight_policy(self):
        before=auto.policy(self.events,'owner','robot')
        self.events[-1]['content']['enabled']=False
        self.assertIsNone(auto.policy(self.events,'owner','robot'))
        self.events[-1]['content']['enabled']=True;self.events[-1]['event_id']='$new-enable'
        self.assertNotEqual(before,auto.policy(self.events,'owner','robot'))

    def test_member_epoch_invalidates_reply(self):
        before=auto.policy(self.events,'owner','robot')
        self.events[2]['event_id']='$rejoined'
        self.assertNotEqual(before,auto.policy(self.events,'owner','robot'))

    def test_other_person_mention_and_notices_do_not_trigger(self):
        event={'type':'m.room.message','origin_server_ts':time.time()*1000,'content':{'msgtype':'m.text','body':'有新的任務問題'}}
        selected=auto.policy(self.events,'owner','robot')
        self.assertTrue(auto.eligible(event,selected))
        event['content']['m.mentions']={'user_ids':['other']}
        self.assertFalse(auto.eligible(event,selected))
        event['content'].pop('m.mentions');event['content']['msgtype']='m.notice'
        self.assertFalse(auto.eligible(event,selected))

    def test_silence_is_valid_but_malformed_reply_is_not(self):
        self.assertIsNone(auto.reply('{"reply":null}'))
        self.assertEqual(auto.reply(json.dumps({'reply':'可以先整理來源'})),'可以先整理來源')
        with self.assertRaises(ValueError):auto.reply('{"action":"execute"}')

    def test_limits_persist_and_duplicates_never_retry(self):
        with sqlite3.connect(':memory:') as c:
            auto.install(c)
            with patch.object(auto.time,'time',return_value=10000):
                self.assertTrue(auto.reserve(c,'actor','room','$one'))
                self.assertFalse(auto.reserve(c,'actor','room','$two'))
            with patch.object(auto.time,'time',return_value=10121):
                self.assertFalse(auto.reserve(c,'actor','room','$one'))
                self.assertTrue(auto.reserve(c,'actor','room','$two'))
            for i in range(auto.DAILY):c.execute('INSERT INTO personal_channel_auto_attempts VALUES (?,?,?,?)',('limited','r'+str(i),'$'+str(i),10000))
            with patch.object(auto.time,'time',return_value=11000):
                self.assertFalse(auto.reserve(c,'limited','fresh-room','$new'))


if __name__=='__main__':unittest.main()
