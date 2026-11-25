"""Regressões do fluxo entre geração, edição salva, fila e entrega."""

from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from dashboard_backend import DashboardBackend
from delivery import render_telegram
from generation import SourceUnavailable
from operations import Store
from runner import process_next, run_once


CREDENTIALS = {
    'TELEGRAM_BOT_TOKEN': 'fake', 'TELEGRAM_CHAT_ID': '1',
    'EVOLUTION_API_URL': 'https://invalid.test', 'EVOLUTION_API_KEY': 'fake',
    'EVOLUTION_API_INSTANCE': 'fake', 'WHATSAPP_NUMBER': '1',
    'GEMINI_API_KEY': 'fake',
}


class RunnerTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.path = Path(temporary.name) / 'operations.db'
        self.store = Store(self.path)
        env = patch.dict('os.environ', CREDENTIALS, clear=True)
        env.start()
        self.addCleanup(env.stop)
        last_file = Path(temporary.name) / 'last_run.json'
        last_run = patch('cache.LAST_RUN_PATH', str(last_file))
        last_run.start()
        self.addCleanup(last_run.stop)

    @staticmethod
    def fixture():
        return {
            'intro': 'Destaques.',
            'novelty': {'new': 1, 'returning': 0},
            'post_ids': [12],
            'items': [{
                'post': {'id': 12, 'title': 'Uma história', 'url': 'https://example.test', 'score': 100},
                'rank': 1, 'summary': {'tldr': 'Uma ideia!', 'tags': ['Ciência']},
                'comment': {'summary': '', 'tone': 'neutro'}, 'is_new': True,
            }],
        }

    @patch('delivery.evolution.html_to_whatsapp', return_value='WhatsApp payload')
    @patch('delivery._whatsapp_connection')
    @patch('delivery._send')
    @patch('generation.generate')
    def test_saved_preview_then_publish_and_retry_only_failed_channel(self, generate, send, check, render):
        import cache
        from evolution import EvolutionError

        generate.return_value = (self.fixture(), {'degraded': False})
        check.side_effect = [EvolutionError('WhatsApp desconectado.'), None]
        backend = DashboardBackend(allow_actions=True, path=self.path, timer=lambda: None)

        backend.submit('preview', 'test', {'request_id': 'preview-0001'})
        self.assertTrue(process_next(self.path))
        send.assert_not_called()
        self.assertEqual(cache.load_last_run_post_ids(), set())

        edition = self.store.list_editions()[0]
        self.assertEqual(edition['status'], 'draft')
        edition_id = edition['id']

        def deliver(channel, payload):
            persisted = self.store.get_edition(edition_id)
            self.assertEqual(payload, persisted['content']['preview'][channel][0])
            return 'remote-id'

        send.side_effect = deliver
        first = backend.submit('publish', 'test', {'edition_id': edition_id})
        second = backend.submit('publish', 'test', {'edition_id': edition_id})
        self.assertEqual(first, second)
        self.assertTrue(process_next(self.path))
        self.assertEqual(self.store.get_edition(edition_id)['status'], 'partial')
        self.assertEqual(cache.load_last_run_post_ids(), {12})
        self.assertEqual(backend.overview()['channels']['whatsapp']['status'], 'failed')

        backend.submit('retry', 'test', {'edition_id': edition_id, 'channel': 'whatsapp'})
        self.assertTrue(process_next(self.path))
        self.assertEqual([call.args[0] for call in send.call_args_list], ['telegram', 'whatsapp'])
        self.assertEqual(self.store.get_edition(edition_id)['status'], 'completed')
        self.assertEqual(backend.overview()['channels']['whatsapp']['status'], 'accepted')

    @patch('generation.generate', side_effect=SourceUnavailable)
    def test_source_failure_and_lock_have_distinct_statuses(self, generate):
        self.assertEqual(run_once(path=self.path)['status'], 'unavailable')
        self.assertEqual(self.store.latest_run()['status'], 'unavailable')
        with self.store.lock():
            self.assertEqual(run_once(path=self.path)['status'], 'busy')
        self.assertEqual(generate.call_count, 1)

    @patch('generation.generate')
    @patch('delivery._send')
    def test_uncertain_part_prevents_resend(self, send, generate):
        from requests import Timeout
        generate.return_value = (self.fixture(), {})
        send.side_effect = Timeout('simulated')
        with patch.dict('os.environ', {'WHATSAPP_NUMBER': ''}):
            result = run_once(path=self.path)
        self.assertEqual(result['status'], 'uncertain')
        job = self.store.enqueue('retry', 'test', {'edition_id': result['edition_id'], 'channel': 'telegram'})
        self.assertTrue(process_next(self.path))
        self.assertEqual(self.store.list_jobs()[0]['id'], job)
        self.assertEqual(self.store.list_jobs()[0]['status'], 'failed')
        self.assertEqual(send.call_count, 1)

    @patch('delivery.telegram.send_message')
    @patch('generation.generate')
    def test_telegram_job_delivers_to_the_configured_destination(self, generate, send):
        generate.return_value = (self.fixture(), {})
        send.return_value = {'result': {'message_id': 42}}
        job_id, created = self.store.enqueue_telegram_digest(999, 200, 'callback-id')
        self.assertTrue(created)
        with patch.dict('os.environ', {'WHATSAPP_NUMBER': ''}):
            self.assertTrue(process_next(self.path))

        send.assert_called_once()
        self.assertEqual(send.call_args.args[1], CREDENTIALS['TELEGRAM_CHAT_ID'])
        run = self.store.latest_run()
        self.assertEqual((run['origin'], run['actor']), ('telegram', 'telegram:200'))
        notice = self.store.next_telegram_notification()
        self.assertEqual((notice['id'], notice['chat_id'], notice['result']['status']), (job_id, 999, 'completed'))

    def test_oversized_telegram_html_is_split_and_escaped(self):
        chunks = render_telegram('<b>' + '&amp;' * 5000 + '</b>')
        self.assertGreater(len(chunks), 1)
        self.assertTrue(all(len(chunk.encode('utf-16-le')) // 2 <= 3900 for chunk in chunks))
        self.assertEqual(sum(chunk.count('&amp;') for chunk in chunks), 5000)
