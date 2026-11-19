"""Verifica o caminho entre o relatório publicado e o painel de leitura."""

from pathlib import Path
from tempfile import TemporaryDirectory
import time
import unittest
from unittest.mock import patch

from dashboard_backend import DashboardBackend
from radar_runner import publish_report


class RadarIntegrationTests(unittest.TestCase):
    def test_publish_reports_observations_and_dashboard_reacts_to_flag(self):
        now = int(time.time())

        class Source:
            def history(self, start, end):
                return [{
                    'id': 19, 'title': 'LLM inference benchmarks for AI models',
                    'url': 'https://example.org/report', 'position': 1, 'feed': 'newstories',
                    'published_at': now - 86400, 'observed_at': now - 120,
                    'score': 14, 'comments': 3,
                }]

            def coverage(self, start, end):
                return [{'observed_at': now - 120, 'status': 'ok'}]

        with TemporaryDirectory() as directory:
            state = Path(directory)
            backend = DashboardBackend(radar_directory=state)
            self.assertFalse(backend.radar_enabled)
            self.assertEqual(backend.radar(7, '')['signals'], [])
            with patch('radar_runner.collect', return_value={'status': 'ok'}):
                publish_report(Source(), state, state / 'report.json', now)
            marker = state / 'enabled'
            marker.touch()
            report = backend.radar(7, '')
            self.assertEqual(report['coverage']['successful'], 1)
            self.assertEqual(report['observations'], 1)
            self.assertEqual(report['generated_at'], now)
            self.assertEqual(report['weekly'], [])
            self.assertEqual(backend.radar(7, 'outro')['signals'], [])
            marker.unlink()
            self.assertFalse(backend.radar_enabled)
