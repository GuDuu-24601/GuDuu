# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Authored regression cases; execution requires owner delegation."""
import unittest
from unittest.mock import Mock
from guduu_personal.channel.channel_progress import ChannelProgress


class ChannelProgressTests(unittest.TestCase):
    def indicator(self, http=None, guard=None, status='sent'):
        return ChannelProgress(http or Mock(), 'https://matrix.invalid', '!room', '@ai', '$source', 'txn', guard or Mock(), lambda: status)

    def test_success_emits_receipt_and_terminal_state(self):
        http = Mock()
        with self.indicator(http) as progress:
            progress.emit('generating')
        self.assertIn('/receipt/m.read/%24source', http.post.call_args.args[0])
        self.assertEqual([c.kwargs['json']['phase'] for c in http.put.call_args_list if 'phase' in c.kwargs['json']], ['processing', 'generating', 'done'])
        self.assertTrue(all(c.kwargs['json']['source'] == '$source' for c in http.put.call_args_list))

    def test_revoked_scope_never_publishes(self):
        http, guard = Mock(), Mock(side_effect=ValueError('revoked'))
        with self.indicator(http, guard):
            pass
        http.post.assert_not_called()
        http.put.assert_not_called()

    def test_transport_failure_does_not_abort_work(self):
        http = Mock()
        http.post.side_effect = OSError('offline')
        http.put.side_effect = OSError('offline')
        with self.indicator(http):
            pass

    def test_failure_is_not_suppressed_or_marked_done(self):
        http = Mock()
        with self.assertRaises(ValueError):
            with self.indicator(http, status='unknown'):
                raise ValueError('generation failed')
        self.assertEqual(http.put.call_args.kwargs['json']['phase'], 'failed')

    def test_process_carries_bounded_details_and_exact_source(self):
        http = Mock()
        indicator = self.indicator(http)
        indicator.record('report_read', summary='Read two sources', sources=[
            dict(title='Message one', event='$one', text='Do not publish raw content'),
            dict(title='Message two', event='$two')])
        content = http.put.call_args.kwargs['json']
        self.assertEqual(content['source'], '$source')
        self.assertEqual(content['run'], 'txn')
        self.assertEqual(content['steps'][0]['summary'], 'Read two sources')
        self.assertEqual(content['steps'][0]['sources'], [
            dict(title='Message one', event='$one'), dict(title='Message two', event='$two')])
        indicator.record('report_read', summary='duplicate')
        self.assertEqual(http.put.call_count, 1)
