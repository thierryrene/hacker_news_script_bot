import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import Mock, patch

from digest_schedule import execute_reserved, next_slot, read_status, tick
from operations import Store

UTC = timezone.utc


class ScheduleTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.store = Store(Path(directory.name) / 'operations.db')
        self.cfg = dict(schedule_time='08:00', schedule_days=list(range(1, 8)),
                        schedule_paused=False, schedule_timezone='America/Sao_Paulo')
        self.state = {'config': self.cfg, 'revision': 1}
        for name in ('migrate_config', 'snapshot'):
            mock = patch('runtime_config.' + name, return_value=self.state)
            mock.start()
            self.addCleanup(mock.stop)

    def at(self, hour, minute, day=25):
        return datetime(2026, 11, day, hour, minute, tzinfo=UTC)

    def test_restart_and_rollback_after_delivery(self):
        self.assertEqual({}, read_status(self.store))
        tick(self.store, now=self.at(10, 59))
        self.assertEqual(read_status(self.store)['next_run'], '2026-11-25T08:00:00-03:00')
        # Restart late, within the host's catch-up window.
        tick(Store(self.store.path), now=self.at(11, 53))
        job = self.store.claim_job()
        run = Mock(return_value={'status': 'completed', 'edition_id': 7})
        outcome = execute_reserved(self.store, job, run, now=self.at(11, 54))
        self.store.finish_job(job['id'], 'completed', result=outcome)
        # Previous compatible tick code sees the same occurrence ledger.
        tick(Store(self.store.path), now=self.at(11, 55))
        self.assertIsNone(self.store.claim_job())
        self.assertEqual(read_status(self.store)['last_occurrence']['result']['edition_id'], 7)
        run.assert_called_once()

    def test_cold_start_pause_and_resume(self):
        tick(self.store, now=self.at(11, 2))
        self.assertIsNone(self.store.claim_job())
        self.assertIn('ativação', read_status(self.store)['last_occurrence']['reason'])
        self.cfg['schedule_paused'] = True
        tick(self.store, now=self.at(11, 0, 26))
        self.assertIsNone(read_status(self.store)['next_run'])
        self.cfg['schedule_paused'] = False
        tick(self.store, now=self.at(11, 3, 26))
        self.assertIsNone(self.store.claim_job())

    def test_pause_applied_after_reservation_and_late_worker(self):
        tick(self.store, now=self.at(11, 0))
        job = self.store.claim_job()
        run = Mock()
        self.cfg['schedule_paused'] = True
        self.assertEqual('skipped', execute_reserved(self.store, job, run, now=self.at(11, 2))['status'])
        self.cfg['schedule_paused'] = False
        self.assertEqual('skipped', execute_reserved(self.store, job, run, now=self.at(12, 1))['status'])
        run.assert_not_called()

    def test_gap_fold_and_weekday(self):
        self.cfg.update(schedule_timezone='America/New_York', schedule_days=[7], schedule_time='02:30')
        spring = datetime(2026, 3, 8, 0, tzinfo=UTC)
        self.assertEqual(next_slot(self.cfg, spring).date().isoformat(), '2026-03-15')
        self.cfg['schedule_time'] = '01:30'
        fall = datetime(2026, 11, 1, 0, tzinfo=UTC)
        self.assertEqual(next_slot(self.cfg, fall).astimezone(UTC).hour, 5)
        after_first = datetime(2026, 11, 1, 5, 31, tzinfo=UTC)
        self.assertEqual(next_slot(self.cfg, after_first).date().isoformat(), '2026-11-08')

    def test_new_timezone_does_not_redeliver_reserved_date(self):
        tick(self.store, now=self.at(11, 0))
        self.cfg.update(schedule_timezone='America/New_York')
        tick(self.store, now=self.at(13, 0))
        self.assertEqual(len(self.store.list_jobs()), 1)
        self.assertIn('reserva', read_status(self.store)['last_occurrence']['reason'])

    def test_recovery_expiration(self):
        tick(self.store, now=self.at(10, 0))
        tick(self.store, now=self.at(12, 3))
        self.assertIsNone(self.store.claim_job())
        self.assertIn('encerrada', read_status(self.store)['last_occurrence']['reason'])
