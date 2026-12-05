"""Run history source, size limits, queueing and PostgREST writes."""
import io
import json
from queue import Queue
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from urllib.error import URLError

from gateway.auth import Identity
from gateway import runs


class HistorySize(unittest.TestCase):
    def test_exact_wire_limit_keeps_the_original_and_one_more_byte_truncates(self):
        content = 'x' * (runs.MAX_FIELD_BYTES - len(json.dumps({'content': ''})))
        original = {'content': content}
        self.assertEqual(runs._shrink(original), (original, False))
        cut, truncated = runs._shrink({'content': content + 'x'})
        self.assertTrue(truncated)
        self.assertLessEqual(len(json.dumps(cut)), runs.MAX_FIELD_BYTES)
        self.assertRegex(cut['content'], r'… \[[1-9][0-9]* more characters\]$')

    def test_lean_unicode_quotes_and_line_breaks_fit_the_budget_with_an_exact_character_count(self):
        content = ('∀ n : ℕ, n = n\n"quoted" \\ 🧮 ' * 12000)
        original = {'content': content, 'environment': 'lean-core', 'count': 1}
        cut, truncated = runs._shrink(original)
        self.assertTrue(truncated)
        self.assertLessEqual(len(json.dumps(cut)), runs.MAX_FIELD_BYTES)
        self.assertEqual((cut['count'], cut['environment']), (1, 'lean-core'))
        prefix, count = cut['content'].rsplit('… [', 1)
        self.assertGreater(len(prefix), 0)
        self.assertTrue(content.startswith(prefix))
        self.assertEqual(count, f'{len(content) - len(prefix)} more characters]')
        self.assertEqual(original['content'], content)

    def test_escaped_lean_notation_is_clipped_even_when_its_character_count_fits(self):
        source = '∀' * (runs.MAX_FIELD_BYTES // 5)
        summary, truncated = runs._shrink({'content': source})
        self.assertTrue(truncated)
        self.assertLessEqual(len(json.dumps(summary)), runs.MAX_FIELD_BYTES)
        prefix, count = summary['content'].split('… [')
        self.assertLess(len(prefix), len(source))
        self.assertEqual(count, f'{len(source) - len(prefix)} more characters]')

    def test_large_structures_and_oversized_field_names_have_bounded_summaries(self):
        values = [{'proof': '∀ x 🧮'}] * 16000
        cut, truncated = runs._shrink({'messages': values, 'okay': False})
        self.assertTrue(truncated)
        self.assertEqual(cut, {'messages': {'_truncated': True, '_bytes': len(json.dumps(values))}, 'okay': False})
        large_key = {'k' * runs.MAX_FIELD_BYTES: 'value'}
        summary, truncated = runs._shrink(large_key)
        self.assertTrue(truncated)
        self.assertEqual(summary, {'_truncated': True, '_bytes': len(json.dumps(large_key))})
        self.assertLessEqual(len(json.dumps(summary)), runs.MAX_FIELD_BYTES)


class HistoryRecorder(unittest.TestCase):
    def recorder(self, key='local-service'):
        settings = SimpleNamespace(supabase_url='http://127.0.0.1:8000', supabase_service_key=key)
        with patch('gateway.runs.threading.Thread') as start:
            recorder = runs.RunRecorder(settings)
        if key:
            start.return_value.start.assert_called_once()
        else:
            start.assert_not_called()
        return recorder

    def record(self, recorder, identity, okay=True, args=None, result=None, request_id='request'):
        recorder.record(identity, 'verify_proof', 'core', args or {'content': 'theorem ex : True := trivial'},
                        result or {'okay': okay, 'info': {'request_id': request_id}},
                        'ok', okay, 7, 2, request_id)

    def test_recorder_keeps_account_and_verdict_and_omits_duplicate_metadata(self):
        recorder = self.recorder()
        for identity, source in [(Identity('key', 'key-id', 'user1'), 'api_key'),
                                 (Identity('admin', 'admin', 'user2'), 'admin'),
                                 (Identity('user', 'sub', 'user3'), 'web')]:
            with self.subTest(source=source):
                self.record(recorder, identity, okay=False)
                row = recorder.queue.get_nowait()
                self.assertEqual(row, {
                    'user_id': identity.user_id, 'tool': 'verify_proof', 'environment': 'core', 'source': source,
                    'key_id': 'key-id' if source == 'api_key' else None, 'status': 'ok', 'error_type': None,
                    'okay': False, 'duration_ms': 7, 'queue_ms': 2, 'request_id': 'request',
                    'request': {'content': 'theorem ex : True := trivial'}, 'response': {'okay': False},
                    'truncated': False,
                })

    def test_response_only_truncation_preserves_the_complete_request_and_error_type(self):
        recorder = self.recorder()
        args = {'content': 'short proof'}
        result = {'error_type': 'lean', 'messages': ['x' * runs.MAX_FIELD_BYTES]}
        self.record(recorder, Identity('user', 'u', 'u'), okay='unknown', args=args, result=result)
        row = recorder.queue.get_nowait()
        self.assertEqual(row['request'], args)
        self.assertTrue(row['truncated'])
        self.assertEqual(row['response']['messages']['_truncated'], True)
        self.assertEqual(row['error_type'], 'lean')
        self.assertIsNone(row['okay'])

    def test_disabled_and_unattributed_requests_are_not_recorded(self):
        with self.assertLogs('runs', 'WARNING'):
            disabled = self.recorder(key=None)
        self.record(disabled, Identity('user', 'u', 'u'))
        self.assertTrue(disabled.queue.empty())
        enabled = self.recorder()
        self.record(enabled, Identity('anon', 'loopback'))
        self.assertTrue(enabled.queue.empty())

    def test_full_queue_keeps_the_earlier_row_and_writer_survives_an_insert_failure(self):
        recorder = self.recorder()
        recorder.queue = Queue(maxsize=1)
        user = Identity('user', 'u', 'u')
        self.record(recorder, user, request_id='first')
        with self.assertLogs('runs', 'WARNING'):
            self.record(recorder, user, request_id='dropped')
        first = recorder.queue.get_nowait()
        self.assertEqual(first['request_id'], 'first')
        recorder.queue = Queue()
        recorder.queue.put_nowait(first)
        self.record(recorder, user, request_id='later')
        recorder.queue.put_nowait(None)
        with patch.object(recorder, '_insert', side_effect=[URLError('unavailable'), None]) as write:
            with self.assertLogs('runs', 'WARNING') as warning:
                recorder._writer()
        self.assertIn('first', warning.output[0])
        self.assertEqual([c.args[0]['request_id'] for c in write.call_args_list], ['first', 'later'])

    def test_postgrest_headers_and_body_for_both_service_key_formats(self):
        row = {'request_id': 'id', 'okay': False, 'request': {'content': '∀ n'}}
        for key in ['eyJfixture', 'sb_secret_fixture']:
            with self.subTest(key_format=key[:3]), patch('gateway.runs.urllib.request.urlopen', return_value=io.BytesIO(b'')) as send:
                self.recorder(key)._insert(row)
            request = send.call_args.args[0]
            self.assertEqual(request.full_url, 'http://127.0.0.1:8000/rest/v1/engine_runs')
            self.assertEqual(request.method, 'POST')
            self.assertEqual(json.loads(request.data), row)
            self.assertEqual(request.get_header('Apikey'), key)
            self.assertEqual(request.get_header('Authorization'), 'Bearer ' + key if key.startswith('eyJ') else None)
            self.assertEqual(request.get_header('Prefer'), 'return=minimal')
            self.assertEqual(send.call_args.kwargs['timeout'], 30)
