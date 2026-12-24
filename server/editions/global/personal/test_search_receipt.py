# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
import unittest,json
from unittest.mock import Mock
class SearchReceiptTests(unittest.TestCase):
    def test_search_context_hold_never_changes_actual_token_receipt(self):
        from guduu_personal.billing.usage_transport import MeteredCall
        journal = Mock()
        meter = MeteredCall(journal, 'personal', 'a'*64, task='t', purpose='dialogue', model='m')
        messages = [{'role': 'user', 'content': 'Q'}]
        meter.search_input_bound = 65536
        meter.reserve(messages, 1024)
        self.assertEqual(journal.reserve_tokens.call_args.args[-2], len(json.dumps(messages).encode()) + 4096 + 65536)
        meter.dispatch()
        receipt = {'prompt_tokens': 10, 'completion_tokens': 2, 'total_tokens': 12}
        meter.finish(receipt)
        self.assertEqual(journal.settle.call_args.args[-1], receipt)
