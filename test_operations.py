"""Operational store tests using only isolated SQLite files."""

from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from operations import Store


class StoreTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / 'operations.db'
        self.store = Store(self.path)

    def create_edition(self):
        run_id = self.store.begin_run('cli', 'operator', 'gemini', 'test-model')
        edition_id = self.store.create_edition(
            run_id,
            {'items': [
                {'post': {'title': 'Notícias de café'}, 'summary': {'tags': ['Dados']}},
            ]},
            'ready',
        )
        return run_id, edition_id

    def test_readonly_uses_configured_path_and_leaves_missing_directory_untouched(self):
        missing = self.path.parent / 'missing' / 'operations.db'
        with patch.dict(os.environ, {'HN_OPERATIONS_DB': str(missing)}):
            reader = Store(readonly=True)
            self.assertIsNone(reader.latest_run())
            self.assertEqual(reader.list_editions(), [])
            self.assertEqual(reader.latest_deliveries(), [])
            self.assertEqual(reader.list_jobs(), [])
            self.assertEqual(reader.get_config(), {})
            self.assertFalse(missing.parent.exists())
            with self.assertRaises(PermissionError):
                reader.enqueue('preview', 'operator', {})
            with self.assertRaises(PermissionError), reader.lock():
                self.fail('Read-only store acquired the operational lock')

    def test_run_history_and_edition_filters(self):
        run_id, edition_id = self.create_edition()
        self.store.finish_run(run_id, 'completed', {'items': 1})
        reader = Store(self.path, readonly=True)
        run = reader.latest_run()
        self.assertEqual(run, reader.get_run(run_id))
        self.assertEqual(run['provider'], 'gemini')
        self.assertEqual(run['stats'], {'items': 1})
        self.assertGreaterEqual(run['duration_seconds'], 0)
        edition = reader.get_edition(edition_id)
        day = edition['created_at'][:10]
        self.assertEqual(reader.list_editions(query='CAFÉ', tag='dados', date_from=day, date_to=day), [edition])
        self.assertEqual(reader.list_editions(tag='dad'), [])
        self.assertEqual(reader.list_editions(date_from='9999-01-01'), [])
        self.assertEqual(reader.list_editions(date_to='0001-01-01'), [])
        self.assertEqual(reader.list_editions(limit=0), [])

    def test_retry_preserves_payload_and_original_attempt(self):
        _, edition = self.create_edition()
        self.store.prepare_delivery(edition, 'telegram', 2, 'message')
        self.store.prepare_delivery(edition, 'telegram', 1, 'first')
        self.store.set_delivery(edition, 'telegram', 2, 'sending')
        self.store.set_delivery(edition, 'telegram', 2, 'failed', error='http_400')
        self.assertEqual(self.store.prepare_delivery(edition, 'telegram', 2, 'replacement')['payload'], 'message')
        self.store.set_delivery(edition, 'telegram', 2, 'sending')
        self.store.set_delivery(edition, 'telegram', 2, 'accepted', remote_id='message-1')
        parts = self.store.list_deliveries(edition)
        self.assertEqual([(part['part'], part['attempts']) for part in parts], [(1, 0), (2, 2)])
        attempts = self.store.list_delivery_attempts(edition)
        self.assertEqual([attempt['status'] for attempt in attempts], ['failed', 'accepted'])
        self.assertEqual(attempts[0]['error'], 'http_400')
        self.assertEqual(attempts[1]['remote_id'], 'message-1')
        with self.assertRaises(ValueError):
            self.store.set_delivery(edition, 'telegram', 2, 'sending')
        _, unsent = self.create_edition()
        self.store.prepare_delivery(unsent, 'telegram', 1, 'unsent')
        self.assertEqual([row['edition_id'] for row in self.store.latest_deliveries()], [edition, edition])
        self.assertNotIn('payload', self.store.latest_deliveries()[0])

    def test_recover_only_in_progress_operations(self):
        run_id, edition = self.create_edition()
        self.store.prepare_delivery(edition, 'telegram', 1, 'uncertain text')
        self.store.prepare_delivery(edition, 'whatsapp', 1, 'pending text')
        self.store.set_delivery(edition, 'telegram', 1, 'sending')
        first = self.store.enqueue('publish', 'operator', {'edition_id': edition}, dedupe_key='publish-1')
        duplicate = self.store.enqueue('publish', 'other', {'edition_id': edition}, dedupe_key='publish-1')
        second = self.store.enqueue('preview', 'operator', {})
        self.assertEqual(first, duplicate)
        self.assertEqual(self.store.claim_job()['id'], first)
        with self.store.lock():
            self.assertEqual(self.store.recover_orphans(), {'deliveries': 1, 'jobs': 1, 'runs': 1})
            self.assertEqual(self.store.recover_orphans(), {'deliveries': 0, 'jobs': 0, 'runs': 0})
        self.assertEqual(self.store.get_run(run_id)['status'], 'interrupted')
        self.assertEqual([row['status'] for row in self.store.list_deliveries(edition)], ['uncertain', 'pending'])
        self.assertEqual(self.store.list_delivery_attempts(edition)[0]['status'], 'uncertain')
        with self.assertRaises(ValueError):
            self.store.set_delivery(edition, 'telegram', 1, 'sending')
        self.assertEqual(self.store.list_jobs()[-1]['status'], 'uncertain')
        self.assertEqual(self.store.claim_job()['id'], second)
        self.assertIsNone(self.store.claim_job())
        self.store.finish_job(second, 'complete', {'edition_id': edition})
        self.assertEqual(self.store.list_jobs()[0]['result'], {'edition_id': edition})

    def test_only_one_claim_succeeds(self):
        job = self.store.enqueue('preview', 'operator', {})
        with ThreadPoolExecutor(max_workers=4) as executor:
            claims = list(executor.map(lambda _: self.store.claim_job(), range(4)))
        self.assertEqual([row['id'] for row in claims if row], [job])

    def test_lock_is_shared_with_other_processes_and_released_on_error(self):
        script = (
            'import sys\n'
            'from operations import BusyError, Store\n'
            'try:\n'
            '    with Store(sys.argv[1]).lock(): pass\n'
            'except BusyError:\n'
            '    sys.exit(23)\n'
        )
        command = [sys.executable, '-c', script, str(self.path)]
        with self.assertRaisesRegex(RuntimeError, 'release'):
            with self.store.lock():
                self.assertEqual(subprocess.run(command, check=False).returncode, 23)
                raise RuntimeError('release')
        self.assertEqual(subprocess.run(command, check=False).returncode, 0)

    def test_save_config_is_audited_and_failed_encoding_leaves_current_value(self):
        self.store.save_config({'max_posts': 15}, 'first')
        self.store.save_config({'max_posts': 10}, 'second')
        with self.assertRaises(TypeError):
            self.store.save_config({'max_posts': object()}, 'third')
        self.assertEqual(Store(self.path, readonly=True).get_config(), {'max_posts': 10})
        with sqlite3.connect(self.path) as connection:
            rows = connection.execute('SELECT actor FROM config_history ORDER BY id').fetchall()
        self.assertEqual(rows, [('first',), ('second',)])


if __name__ == '__main__':
    unittest.main()
