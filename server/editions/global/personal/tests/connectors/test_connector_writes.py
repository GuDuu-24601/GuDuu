# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Authenticated dispatcher checks; external provider calls replaced by fixtures."""
import unittest
from unittest.mock import Mock, patch
from types import SimpleNamespace
import test_sessions as fixture
from guduu_personal.connectors import connector_writes as writes
from guduu_personal.connectors import connector_write_journal as journal

class Writes(unittest.TestCase):
    call=fixture.Sessions.call
    def setUp(self):
        fixture.Sessions.setUp(self)
        with fixture.service.database() as c:c.execute('DELETE FROM personal_connector_writes')
        initial=self.call().json;self.thread=initial['thread'];self.turn='b'*32
        async def generate(*args,**kwargs):return 'Proposed fixture write',{}
        with patch.object(fixture.service,'generate',generate):
            result=self.call({'action':'send','revision':initial['revision'],'thread':self.thread,'id':self.turn,'text':'Prepare a fixture message','consent':True})
        self.assertEqual(result.status_code,200)
        self.adapter=SimpleNamespace(validate=lambda v:v,binding=lambda a:'binding',
            preflight=Mock(return_value=({'target':'Known'},'binding')),
            dispatch=Mock(return_value={'id':'result'}),readback=Mock(return_value={'id':'result'}))
        self.mock=patch.dict(writes.ADAPTERS,{'fixture.message':self.adapter});self.mock.start();self.addCleanup(self.mock.stop)
    def prepare(self):
        return self.call({'action':'connector_write_prepare','revision':'','id':'a'*32,'thread':self.thread,'turn':self.turn,'operation':'fixture.message','payload':{'text':'Exact'}})
    def test_prepare_requires_owned_source_and_confirm_once(self):
        p=self.prepare();self.assertEqual(p.status_code,200);value=p.json['connector_write']
        self.adapter.dispatch.assert_not_called()
        body={'action':'connector_write_confirm','revision':'','id':'a'*32,'digest':value['digest'],'consent':True}
        result=self.call(body);self.assertEqual(result.status_code,200);self.assertEqual(result.json['connector_write']['state'],'verified')
        self.assertEqual(self.call(body).status_code,200);self.assertEqual(self.adapter.dispatch.call_count,1)
        other=self.call({'action':'connector_write_status','revision':'','id':'a'*32},actor='two')
        self.assertEqual(other.status_code,404)
    def test_deleting_source_removes_history_and_prevents_dispatch(self):
        value=self.prepare().json['connector_write']
        with fixture.service.database() as c:c.execute('INSERT INTO deleted_conversations VALUES(?,?,?)',('one',self.thread,1))
        result=self.call({'action':'connector_write_confirm','revision':'','id':'a'*32,'digest':value['digest'],'consent':True})
        self.assertEqual(result.status_code,409);self.adapter.dispatch.assert_not_called()
        result=self.call({'action':'connector_write_list','revision':''})
        self.assertEqual(result.json['connector_writes']['items'],[])
    def test_unowned_or_nonexistent_source_cannot_prepare(self):
        body={'action':'connector_write_prepare','revision':'','id':'a'*32,'thread':self.thread,'turn':self.turn,'operation':'fixture.message','payload':{'text':'Exact'}}
        self.assertEqual(self.call(body,actor='two').status_code,409)
        self.assertEqual(self.call({**body,'turn':'c'*32}).status_code,409)
        self.adapter.preflight.assert_not_called()
    def test_schema_rejects_unknown_fields_and_operations(self):
        body={'action':'connector_write_prepare','revision':'','id':'a'*32,'thread':self.thread,'turn':self.turn,'operation':'shell','payload':{}}
        self.assertEqual(self.call(body).status_code,400)
        self.assertEqual(self.call({**body,'extra':True}).status_code,400)
