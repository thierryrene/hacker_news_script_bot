import json
import os
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

import runtime_config as cfg
from operations import Store
from runner import process_next


class ConfigContractTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / 'ops.db'
        self.legacy = self.path.with_name('settings.json')
        self.enterContext(patch('settings.SETTINGS_PATH', self.legacy))
        self.enterContext(patch.dict(os.environ, {}, clear=True))
        self.store = Store(self.path)

    def request(self, changes, key='one', revision=0, restore=None, actor='alice'):
        return cfg.request_change(self.store, changes, actor=actor, origin='dashboard',
                                  expected_revision=revision, request_id=key, restore_revision=restore)

    def test_migrate_old_schema_and_partial_history_twice(self):
        # Old deployed schema had no revision column and an unversioned JSON blob per write.
        with sqlite3.connect(self.path) as conn:
            conn.execute('ALTER TABLE runs DROP COLUMN config_revision')
            conn.execute('DROP TABLE config_audit')
            conn.execute('DROP TABLE worker_state')
        self.legacy.write_text(json.dumps({'llm_provider': 'openai', 'llm_model': 'gpt-4o'}))
        self.store.save_config({'max_posts': 4}, 'old-operator')
        old_reader = Store(self.path, readonly=True)
        self.assertEqual(old_reader.config_revisions()[0]['actor'], 'old-operator')
        self.assertIsNone(old_reader.worker_state())
        migrated = cfg.migrate_config(Store(self.path))
        self.assertEqual(migrated['config']['llm_provider'], 'openai')
        self.assertEqual(migrated['config']['max_posts'], 4)
        self.legacy.unlink()
        self.assertEqual(cfg.migrate_config(Store(self.path)), migrated)
        self.assertEqual(cfg.snapshot(old_reader), migrated)
        self.assertEqual(len(self.store.config_revisions()), 2)
        allowed = cfg.model_catalog(migrated['config'], gemini_only=True, gemini_models=[])
        self.assertEqual([m['id'] for m in allowed['openai']['models']], ['gpt-4o'])

    def test_restart_conflict_duplicate_and_restore(self):
        first = self.request({'max_posts': 2})
        second = self.request({'min_score': 45}, 'two')
        self.assertEqual(self.store.claim_job()['id'], first)
        self.assertTrue(process_next(store=Store(self.path)))
        saved = self.store.get_settings_job(first)
        self.assertEqual(saved['result']['revision'], 1)
        self.assertTrue(process_next(store=Store(self.path)))
        self.assertIn('Conflito', self.store.get_settings_job(second)['error'])
        self.assertEqual(self.request({}, key='one'), first)
        revision, baseline = self.store.config_revisions()
        self.assertEqual(revision['changes'], {'max_posts': {'before': 15, 'after': 2}})
        self.assertEqual((revision['origin'], revision['actor']), ('dashboard', 'alice'))
        self.assertEqual(baseline['revision'], 0)
        restored = self.request({}, 'restore', revision=1, restore=0)
        with patch('runtime_config.os.environ', {'GEMINI_API_KEY': 'fake', 'TELEGRAM_BOT_TOKEN': 'fake',
                                                'TELEGRAM_CHAT_ID': '100'}):
            self.assertTrue(process_next(store=self.store))
        self.assertEqual(self.store.get_settings_job(restored)['result']['revision'], 2)
        self.assertEqual(cfg.snapshot(self.store)['config'], baseline['config'])

    def test_queued_legacy_request_and_credential_rejection(self):
        legacy = {k: v for k, v in cfg.DEFAULTS.items() if k in
                  ('llm_provider', 'llm_model', 'telegram_enabled', 'whatsapp_enabled', 'min_score', 'max_posts')}
        job_id = self.store.enqueue('settings', 'operator', {'config': {**legacy, 'min_score': 80}})
        with patch.dict(os.environ, GEMINI_API_KEY='test', TELEGRAM_CHAT_ID='100', TELEGRAM_BOT_TOKEN='test'):
            process_next(store=self.store)
        revision = cfg.snapshot(self.store)
        self.assertEqual(revision['config']['min_score'], 80)
        self.assertEqual(self.store.get_settings_job(job_id)['status'], 'completed')
        change = self.request({'llm_model': 'gemini-2.5-pro'}, revision=revision['revision'])
        process_next(store=self.store)
        self.assertIn('credencial', self.store.get_settings_job(change)['error'])
        self.assertEqual(cfg.snapshot(self.store), revision)

    def test_schedule_and_provider_validation_and_extension(self):
        for fields in ({'schedule_timezone': '../tmp'}, {'schedule_time': '25:00'},
                       {'schedule_days': [True]}, {'schedule_days': []}, {'schedule_paused': 1},
                       {'extra_models': {'unknown': ['test-model']}}):
            with self.subTest(fields=fields), self.assertRaises(ValueError):
                cfg.validated_config({**cfg.DEFAULTS, **fields})
        custom = {**cfg.DEFAULTS, 'llm_model': 'model-2026', 'extra_models': {'gemini': ['model-2026']}}
        self.assertEqual(cfg.validated_config(custom), custom)

    def test_applied_snapshot_distinct_from_last_observation(self):
        run = self.store.begin_run('scheduled', 'test', 'old', 'old')
        self.store.finish_run(run, 'failed', {'active_config': {'min_score': 11}})
        self.assertEqual(cfg.configuration(self.store, defaults={'min_score': 11})['min_score'], 50)
        self.store.observe_worker({'configured': {'gemini': False}})
        self.assertEqual(self.store.worker_state()['configured'], {'gemini': False})

    def test_destination_changed_after_confirmation_requires_new_confirmation(self):
        from delivery import destinations
        credentials = {'TELEGRAM_BOT_TOKEN': 'fake', 'TELEGRAM_CHAT_ID': '-1000001'}
        with patch.dict(os.environ, credentials):
            old = destinations(cfg.DEFAULTS)
        run = self.store.begin_run('preview', 'test', 'gemini', 'model')
        edition_id = self.store.create_edition(run, {'destinations': old}, 'draft')
        with patch.dict(os.environ, {**credentials, 'TELEGRAM_CHAT_ID': '-1000002'}):
            for action in ('publish', 'retry', 'telegram_digest'):
                with self.subTest(action=action):
                    self.store.enqueue(action, 'operator', {'edition_id': edition_id,
                                       'channel': 'telegram', 'fingerprint': old['fingerprint']})
                    with patch('runner._run') as generate, patch('runner._finish_delivery') as send:
                        process_next(store=self.store)
                        generate.assert_not_called()
                        send.assert_not_called()
                    self.assertIn('destinos', self.store.list_jobs()[0]['error'])
            current = self.store.worker_state()['destinations']
            self.assertNotEqual(old['fingerprint'], current['fingerprint'])
            self.assertNotIn('1000002', str(current))
            self.store.enqueue('publish', 'operator', {'edition_id': edition_id, 'fingerprint': current['fingerprint']})
            with patch('runner._finish_delivery', return_value=('completed', None)) as send:
                process_next(store=self.store)
                send.assert_called_once()
