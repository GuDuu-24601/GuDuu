# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Fixed schema, command fidelity, preview and checkpoint boundaries."""
import json
import unittest
from unittest.mock import Mock, patch
import httpx
from guduu_personal.terminal import local_coding
import terminal_decision_schema as schema
from guduu_personal.billing import usage_transport
from terminal_stream import visible_reply


class TerminalSchemaTests(unittest.TestCase):
    def test_schema_and_copy_isolation(self):
        value = schema.output_format(schema.FORMAT, 'claude-opus-5-5')
        self.assertEqual(set(value['schema']['required']), set(value['schema']['properties']))
        self.assertFalse(value['schema']['additionalProperties'])
        value['schema']['properties'].clear()
        self.assertEqual(len(schema.output_format(schema.FORMAT, 'claude-opus-5-5')['schema']['properties']), 6)

    def test_unsupported_formats_fail(self):
        for identifier, model in (({}, 'claude-opus-5-5'), ('unknown', 'claude-opus-5-5'),
                                  (schema.FORMAT, 'google/gemini-3.8-flash'),
                                  (schema.FORMAT, 'claude-fable-5-1')):
            with self.assertRaises(ValueError):schema.output_format(identifier, model)

    def test_multiline_script_and_existing_bounds(self):
        command = 'cat <<\'PY\' > sample.py\nprint("quote \\\\ slash")\nPY\n'
        value = dict(action='command', title='Write', command=command, reply='Writing', plan=[], notes='')
        self.assertEqual(local_coding.decode(json.dumps(value))['command'], command)
        value['command'] = 'x' * 6001
        with self.assertRaises(ValueError):local_coding.decode(json.dumps(value))
        with self.assertRaises(ValueError):local_coding.decode('{"action":"reply","action":"command"}')



    def test_transport_and_checkpoint_separation(self):
        settings = {'model':'opaque', 'endpoint':'https://example.invalid', 'key':'fixture',
                    '_selection':{'actual_model':'claude-opus-5-5'}}
        client = Mock()
        client.post.return_value = httpx.Response(200, json={'choices':[]})
        messages = [{'role':'user','content':'test'}]
        with patch.object(usage_transport.task_budget, 'key', return_value='key') as key, patch.object(usage_transport.task_budget, 'checkpoint', return_value=None):
            usage_transport.post(client,settings,messages=messages,max_tokens=8192)
            self.assertEqual(key.call_args.args, ('http',[messages,8192]))
            usage_transport.post(client,settings,messages=messages,max_tokens=8192,decision_format=schema.FORMAT)
            self.assertEqual(key.call_args.args, ('http',[messages,8192,schema.FORMAT]))
            self.assertEqual(client.post.call_args.kwargs['json']['decision_format'], schema.FORMAT)
        client.reset_mock()
        with self.assertRaises(ValueError):usage_transport._post(client,settings,messages=messages,max_tokens=8192,decision_format={'schema':{}})
        client.post.assert_not_called()

    def test_stream_only_previews_reply(self):
        value = dict(action='command', title='Run', command='echo SECRET_COMMAND', reply='Line one\nQuoted "text"', plan=[], notes='')
        wire = json.dumps(value)
        previous = ''
        for end in range(len(wire)+1):
            current = visible_reply(wire[:end])
            self.assertTrue(current.startswith(previous))
            self.assertNotIn('SECRET_COMMAND', current)
            previous = current
        self.assertEqual(previous, value['reply'])
