import os
import unittest
from unittest.mock import patch

from test_related_indices import FakeEs, make_env, software_docs, core, m


class LogLimits(unittest.TestCase):
    def invoke(self, tool, args):
        docs = software_docs()
        docs[1]['_source'].update(level='ERROR', message='payment failed', stack_trace='TimeoutException\n' + 'x' * 5000)
        with patch.object(m, 'resolve_env', return_value=make_env()), patch.object(
                core, 'call', side_effect=FakeEs(docs)), patch.dict(os.environ, {'ELK_MCP_MAX_CHARS': '256'}):
            return m.handle_tool(tool, dict(related='off', **args))

    def test_trace_alias_large_stack(self):
        text = self.invoke('elk_trace', dict(trace='t-1', full=True))
        self.assertLessEqual(len(text), 256)
        for part in ('payment failed', 'TimeoutException', 'ERROR', 'total=2', 'size'):
            self.assertIn(part, text)

    def test_json_over_budget(self):
        with self.assertRaisesRegex(core.ElkError, 'size'):
            self.invoke('elk_search', dict(json=True))

    def test_requested_columns_stay_private(self):
        text = self.invoke('elk_search', dict(columns='traceId', full=True))
        self.assertNotIn('payment failed', text)

    def test_invalid_inputs(self):
        for tool, args, label in (
                ('elk_trace', {}, 'trace_id'), ('elk_search', {'size': -1}, 'size'),
                ('elk_search', {'size': True}, 'size'), ('elk_agg', {'top': 201}, 'top'),
                ('elk_query_dsl', {}, 'body'), ('elk_query_dsl', {'body': []}, 'body')):
            with self.subTest(tool=tool, args=args), self.assertRaisesRegex(core.ElkError, label):
                self.invoke(tool, args)
