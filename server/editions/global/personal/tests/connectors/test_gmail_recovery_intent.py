# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Connection recovery offers an authorization card without reading provider data."""
import unittest
from unittest.mock import patch
from guduu_personal.context import conversation_connections as connections
from judgment_schema import normalize

class RecoveryIntent(unittest.TestCase):
    def test_missing_mail_scope_returns_card_without_reading(self):
        states={'google':{'status':'connected','configured':True,'gmail_readable':False,'youtube_readable':True}}
        with patch.object(connections.capability_catalog,'connections',return_value=states), patch.object(connections.google_connection,'gmail_read') as read:
            _, cards=connections.prepare(None,'owner',{},'gmail_connect')
        read.assert_not_called()
        self.assertEqual(cards,[{'provider':'google','service':'gmail','status':'permission_required','action':'google_gmail_start','available':True}])

    def test_recovery_intent_survives_validation_but_does_not_grant_reads(self):
        from guduu_personal.connectors import connector_tools
        route=normalize({'intent':'reply','task_type':'general','difficulty':'standard','connection':'gmail_connect','needs_planning':True})
        self.assertEqual(route['connection'],'gmail_connect')
        self.assertEqual(connector_tools.requested(route),[])

    def test_connected_recovery_does_not_read_or_request_duplicate_consent(self):
        states={'google':{'status':'connected','configured':True,'gmail_readable':True}}
        with patch.object(connections.capability_catalog,'connections',return_value=states),patch.object(connections.google_connection,'gmail_read') as read:
            _,cards=connections.prepare(None,'owner',{},'gmail_connect')
        read.assert_not_called(); self.assertEqual(cards,[])

    def test_cards_match_requested_services_and_live_grants(self):
        states = {name: {'status':'disconnected','configured':name != 'slack','readable':name == 'notion'}
                  for name in ('notion','dropbox','slack')}
        with patch.object(connections.capability_catalog,'connections',return_value=states):
            prompt,cards = connections.prepare(None,'owner',{},'none',read_services=list(states))
            _,empty = connections.prepare(None,'owner',{},'none')
        self.assertEqual([(v['action'],v['available']) for v in cards],
                         [('dropbox_start',True),('slack_start',False)])
        self.assertIn('dropbox_start',prompt)
        self.assertEqual(empty,[])
