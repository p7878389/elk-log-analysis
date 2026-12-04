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

    def test_formatting_peak_independent_of_large_stack(self):
        import tracemalloc
        src = dict(message='request failed', level='ERROR', stack_trace='TimeoutException\n' + 'x' * 2000000)
        r = dict(env=make_env(), index='logs', hits=[{'_source': src}] * 8, notes=[], total=8, took=1)
        for args in ({'full': True}, {'json': True}):
            with self.subTest(args=args):
                tracemalloc.start()
                try:
                    if args.get('json'):
                        with self.assertRaisesRegex(core.ElkError, 'JSON'):
                            core.budgeted_result(r, args, core.parse_tz('+08:00'), 512)
                    else:
                        text = core.budgeted_result(r, args, core.parse_tz('+08:00'), 512)
                        self.assertIn('TimeoutException', text)
                    peak = tracemalloc.get_traced_memory()[1]
                finally:
                    tracemalloc.stop()
                self.assertLess(peak, 1024 * 1024)

    def test_exact_budget_preserves_output(self):
        tz = core.parse_tz('+08:00')
        r = dict(env=make_env(mask=True), index='logs', hits=software_docs(), notes=['# info'], total=3, took=1)
        r['hits'][0]['_source']['message'] = '联系方式 13812345678\nnext'
        for args in ({}, {'full': True}, {'json': True}, {'columns': 'traceId,message'}):
            with self.subTest(args=args):
                expected = core.budgeted_result(r, args, tz, 0)
                self.assertIn('138****5678', expected)
                self.assertEqual(core.budgeted_result(r, args, tz, len(expected)), expected)

    def test_trace_related_sections_share_budget(self):
        from test_related_indices import algo_docs, TZ
        with patch.object(core, 'call', side_effect=FakeEs(software_docs() + algo_docs())):
            args = dict(trace='t-1', since='7d')
            full = core.op_trace(make_env(), args, TZ, False)
            self.assertEqual(core.op_trace(make_env(), args, TZ, False, len(full)), full)
            short = core.op_trace(make_env(), args, TZ, False, len(full) - 1)
            self.assertLess(len(short), len(full))
            self.assertIn('关联追踪输出已省略', short)
