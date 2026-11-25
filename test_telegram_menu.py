"""Testes do menu Telegram (autorização e callbacks)."""

import os
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from requests import Timeout

import settings
from dashboard_backend import DashboardBackend
from operations import Store
from runner import process_next
from runtime_config import migrate_config, snapshot
import telegram_menu


class TelegramMenuTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self._orig_path = settings.SETTINGS_PATH
        settings.SETTINGS_PATH = os.path.join(self._tmp.name, 'settings.json')
        env = patch.dict(os.environ, {
            'TELEGRAM_CHAT_ID': '100', 'TELEGRAM_BOT_TOKEN': 'fake', 'GEMINI_API_KEY': 'fake', 'TELEGRAM_ADMIN_IDS': '200,300', 'ANTHROPIC_API_KEY': 'fake',
            'HN_OPERATIONS_DB': os.path.join(self._tmp.name, 'operations.db'),
        }, clear=True)
        env.start()
        self.addCleanup(env.stop)

    def tearDown(self):
        settings.SETTINGS_PATH = self._orig_path
        self._tmp.cleanup()

    def test_authorized_by_chat(self):
        self.assertTrue(telegram_menu.is_authorized('100', '999'))

    def test_authorized_by_admin(self):
        self.assertTrue(telegram_menu.is_authorized('999', '200'))

    def test_unauthorized(self):
        self.assertFalse(telegram_menu.is_authorized('999', '888'))

    @patch('telegram_menu.telegram.edit_message')
    @patch('telegram_menu.telegram.answer_callback')
    def test_set_model_callback(self, mock_answer, mock_edit):
        original = migrate_config(Store())
        rows = telegram_menu.models_markup('anthropic')['inline_keyboard']
        data = next(row[0]['callback_data'] for row in rows if 'Haiku' in row[0]['text'])
        callback = {
            'id': 'cb1',
            'data': data,
            'from': {'id': 200},
            'message': {'chat': {'id': 100}, 'message_id': 1},
        }
        telegram_menu.handle_callback('token', callback)
        mock_edit.assert_called_once()
        mock_answer.assert_called_once()
        self.assertIn('Aguardando o worker', mock_edit.call_args.args[3])
        self.assertEqual(snapshot(Store(readonly=True)), original)
        self.assertTrue(process_next())
        cfg = snapshot(Store(readonly=True))['config']
        self.assertEqual(cfg['llm_provider'], 'anthropic')
        self.assertEqual(cfg['llm_model'], 'claude-3-5-haiku-20241022')
        panel = DashboardBackend(path=os.environ['HN_OPERATIONS_DB'])
        self.assertEqual(panel.get_settings()['config']['llm_model'], cfg['llm_model'])

        telegram_menu.handle_callback('token', {**callback, 'id': 'outro-callback'})
        self.assertTrue(process_next())
        rejected = Store().list_jobs()[0]
        self.assertEqual(rejected['status'], 'failed')
        telegram_menu.handle_callback('token', {**callback, 'data': f'n:job:{rejected["id"]}'})
        self.assertIn('rejeitada', mock_edit.call_args.args[3])
        self.assertIn('08:00', telegram_menu.status_text())
        self.assertIn('WhatsApp', telegram_menu.status_text())

    @staticmethod
    def digest_callback(callback_id, chat_id=999, user_id=200):
        return {
            'id': callback_id, 'data': 'a:run', 'from': {'id': user_id},
            'message': {'chat': {'id': chat_id}, 'message_id': 1},
        }

    def open_confirmation(self, callback):
        with patch('telegram_menu.telegram.edit_message') as edit:
            telegram_menu.handle_callback('token', callback)
        self.assertIn('Telegram · ••••', edit.call_args.args[3])
        data = edit.call_args.kwargs['reply_markup']['inline_keyboard'][0][0]['callback_data']
        self.assertLessEqual(len(data.encode()), 64)
        return {**callback, 'id': callback['id'] + '-confirm', 'data': data}

    @patch('telegram_menu.telegram.send_message')
    @patch('telegram_menu.telegram.answer_callback')
    def test_requests_go_to_worker_and_only_origin_receives_result(self, answer, send):
        first = self.open_confirmation(self.digest_callback('first-click'))
        second = self.open_confirmation(self.digest_callback('second-click', chat_id=200, user_id=300))
        self.assertEqual(Store().list_jobs(), [])
        telegram_menu.handle_callback('token', first)
        job, = Store().list_jobs()
        self.assertEqual(job['status'], 'queued')
        self.assertEqual(job['actor'], 'telegram:200')
        self.assertIn(f'#{job["id"]} registrado', answer.call_args.args[2])
        telegram_menu.handle_callback('token', second)
        self.assertIn('já foi solicitado', answer.call_args.args[2])
        telegram_menu.notify_finished_jobs('token')
        send.assert_not_called()

        with patch('runner._run', return_value={'status': 'partial'}) as run:
            self.assertTrue(process_next())
        _, origin, actor, preview = run.call_args.args
        self.assertEqual((origin, actor, preview), ('telegram', 'telegram:200', False))

        # Both callbacks can be replayed after a restart and after the job finishes.
        telegram_menu.handle_callback('token', first)
        telegram_menu.handle_callback('token', second)
        self.assertEqual(len(Store().list_jobs()), 1)
        telegram_menu.notify_finished_jobs('token')
        telegram_menu.notify_finished_jobs('token')
        send.assert_called_once()
        self.assertEqual(send.call_args.args[1], 999)
        self.assertIn('Envio parcial', send.call_args.args[2])

    @patch('telegram_menu.telegram.answer_callback')
    def test_unauthorized_digest_does_not_enqueue(self, answer):
        telegram_menu.handle_callback('token', self.digest_callback('unauthorized', user_id=400))
        answer.assert_called_once_with('token', 'unauthorized', 'Sem permissão.', show_alert=True)
        self.assertEqual(Store().list_jobs(), [])

    @patch('telegram_menu.telegram.answer_callback')
    def test_queue_failure_does_not_confirm_registration(self, answer):
        confirmation = self.open_confirmation(self.digest_callback('failed'))
        answer.reset_mock()
        with patch.object(Store, 'enqueue_telegram_digest', side_effect=sqlite3.OperationalError):
            telegram_menu.handle_callback('token', confirmation)
        answer.assert_called_once_with(
            'token', 'failed-confirm', 'Não foi possível registrar a solicitação.', show_alert=True,
        )
        self.assertEqual(Store().list_jobs(), [])

    @patch('telegram_menu.telegram.answer_callback')
    def test_new_recipient_even_with_same_suffix_needs_new_confirmation(self, answer):
        with patch.dict('os.environ', {'TELEGRAM_CHAT_ID': '11100001234'}):
            confirmed = self.open_confirmation(self.digest_callback('confirm-route'))
        with patch.dict('os.environ', {'TELEGRAM_CHAT_ID': '22200001234'}):
            telegram_menu.handle_callback('token', confirmed)
        self.assertIn('Destinos alterados', answer.call_args.args[2])
        self.assertEqual(Store().list_jobs(), [])

    @patch('telegram_menu.telegram.answer_callback')
    def test_confirmation_is_bound_to_administrator(self, answer):
        confirmed = self.open_confirmation(self.digest_callback('confirm-actor'))
        telegram_menu.handle_callback('token', {**confirmed, 'from': {'id': 300}})
        self.assertIn('seu menu', answer.call_args.args[2])
        self.assertEqual(Store().list_jobs(), [])

    @patch('telegram_menu.telegram.send_message')
    def test_temporary_notification_failure_is_retried_from_the_store(self, send):
        store = Store()
        job_id, _ = store.enqueue_telegram_digest(999, 200, 'transient')
        store.claim_job()
        store.finish_job(job_id, 'failed')
        send.side_effect = [Timeout, None]
        telegram_menu.notify_finished_jobs('token')
        self.assertIsNone(Store().next_telegram_notification())

        with patch('operations._now', return_value='9999-01-01'):
            telegram_menu.notify_finished_jobs('token')
        self.assertEqual(send.call_count, 2)
        self.assertIn('Falha ao executar o resumo', send.call_args.args[2])
        self.assertIsNone(Store().next_telegram_notification())


if __name__ == '__main__':
    unittest.main()
