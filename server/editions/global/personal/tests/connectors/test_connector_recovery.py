# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Worker readback stays bounded and never dispatches a provider write."""
import time
from unittest.mock import patch
import test_connector_writes as fixtures
from guduu_personal.connectors import connector_writes as writes
from guduu_personal.connectors import connector_write_journal as journal
import test_sessions as fixture
import unittest

class Recovery(unittest.TestCase):
    setUp=fixtures.Writes.setUp
    call=fixtures.Writes.call
    prepare=fixtures.Writes.prepare
    def uncertain(self):
        value=self.prepare().json['connector_write']
        self.adapter.dispatch.side_effect=TimeoutError()
        self.call({'action':'connector_write_confirm','revision':'','id':'a'*32,'digest':value['digest'],'consent':True})
        with fixture.service.database() as c:c.execute('UPDATE personal_connector_writes SET updated=0')
        return value
    def test_worker_reads_confirmed_result_without_repeat_send(self):
        self.uncertain()
        self.assertEqual(writes.tick(fixture.service),1)
        self.assertEqual(self.adapter.dispatch.call_count,1)
        with fixture.service.database() as c:self.assertEqual(journal.load(fixture.service,c,'one','a'*32)[0]['state'],'verified')
        self.assertEqual(writes.tick(fixture.service),0)
    def test_prepared_records_are_never_executed_by_worker(self):
        self.prepare();self.assertEqual(writes.tick(fixture.service),0)
        self.adapter.dispatch.assert_not_called();self.adapter.readback.assert_not_called()
    def test_unknown_readback_is_rate_limited_then_requires_user(self):
        self.uncertain();self.adapter.readback.return_value=None
        now=time.time()
        for attempt in range(4):
            instant=now+attempt*1801
            with patch.object(journal.time,'time',return_value=instant):self.assertEqual(writes.tick(fixture.service,instant),1)
            self.assertEqual(writes.tick(fixture.service,instant+1),0)
        self.assertEqual(writes.tick(fixture.service,now+5*1801),0)
        with fixture.service.database() as c:self.assertEqual(journal.load(fixture.service,c,'one','a'*32)[0]['state'],'needs_input')
        self.assertEqual(self.adapter.dispatch.call_count,1);self.assertEqual(self.adapter.readback.call_count,4)
    def test_deleted_source_blocks_background_read(self):
        self.uncertain()
        with fixture.service.database() as c:c.execute('INSERT INTO deleted_conversations VALUES(?,?,?)',('one',self.thread,1))
        self.assertEqual(writes.tick(fixture.service),0);self.adapter.readback.assert_not_called()
    def test_revoked_binding_stops_background_provider_access(self):
        self.uncertain();self.adapter.binding=lambda account:'revoked'
        self.assertEqual(writes.tick(fixture.service),0)
        self.adapter.readback.assert_not_called()
        with fixture.service.database() as c:
            row,data=journal.load(fixture.service,c,'one','a'*32)
            self.assertEqual(row['state'],'needs_input')
            self.assertEqual(data['history'][-1]['reason'],'authorization_changed')
