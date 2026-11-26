import os
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import patch
from zoneinfo import ZoneInfo

import cache
from credential_store import effective_environment, replace
from runtime_config import DEFAULTS, delivery_destination, radar_collection_due, validated_config


class AdminIntegrationTest(unittest.TestCase):
    def test_rotation_replaces_only_allowed_key_and_keeps_file_private(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory, 'credentials.json')
            with patch.dict(os.environ, {'HN_CREDENTIAL_FILE': str(path), 'GEMINI_API_KEY': 'old'}):
                replace(path, 'GEMINI_API_KEY', 'new')
                self.assertEqual(effective_environment()['GEMINI_API_KEY'], 'new')
                self.assertEqual(path.stat().st_mode & 0o777, 0o600)
                with self.assertRaises(ValueError):
                    replace(path, 'EVOLUTION_API_URL', 'untrusted')
                self.assertEqual(effective_environment()['GEMINI_API_KEY'], 'new')

    def test_destinations_override_environment_and_validate(self):
        config = validated_config({**DEFAULTS, 'telegram_destination': '-123456'})
        self.assertEqual(delivery_destination('telegram', config, {'TELEGRAM_CHAT_ID': '333'}), '-123456')
        with self.assertRaises(ValueError):
            validated_config({**DEFAULTS, 'whatsapp_destination': 'https://invalid'})

    def test_radar_respects_moved_digest_window(self):
        config = {**DEFAULTS, 'schedule_time': '14:00'}
        local = datetime(2026, 11, 26, 14, 20, tzinfo=ZoneInfo('America/Sao_Paulo'))
        self.assertFalse(radar_collection_due(config, local))
        self.assertTrue(radar_collection_due(config, local.replace(hour=16)))
        self.assertFalse(radar_collection_due({**config, 'radar_paused': True}, local.replace(hour=16)))

    def test_comment_cache_rejects_old_editorial_signature(self):
        with tempfile.TemporaryDirectory() as directory:
            with patch.object(cache, 'DB_PATH', str(Path(directory, 'cache.db'))):
                cache.init_db()
                cache.save_comment_summary(1, 'Resumo', 10, signature='old')
                self.assertIsNotNone(cache.get_comment_summary(1, 10, signature='old'))
                self.assertIsNone(cache.get_comment_summary(1, 10, signature='new'))
