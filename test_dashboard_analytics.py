"""Relatórios sobre bases temporárias com datas e estados conhecidos."""

from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from dashboard_analytics import build_report
from dashboard_assets.analytics import analytics_view
from operations import Store


class AnalyticsTests(unittest.TestCase):
    def setUp(self):
        fixture = TemporaryDirectory()
        self.addCleanup(fixture.cleanup)
        self.path = Path(fixture.name) / 'operations.db'
        self.store = Store(self.path)
        self.today = date(2026, 11, 20)

    def edition(self, timestamp, status, posts, stats=None):
        items = [
            {'post': {'id': id, 'title': title, 'score': score, 'descendants': 3},
             'summary': {'tags': tags}}
            for id, title, score, tags in posts
        ]
        with patch('operations._now', return_value=timestamp):
            run_id = self.store.begin_run('manual', 'test', 'gemini', 'test')
            edition_id = self.store.create_edition(run_id, {'items': items, 'preview': 'PRIVATE'}, status)
        self.store.finish_run(run_id, status, stats=stats)
        return edition_id

    def test_date_windows_count_unique_articles_and_group_90_days(self):
        self.edition('2026-11-14T02:59:59+00:00', 'completed', [(7, 'Último dia fora', 400, ['Outro'])])
        self.edition('2026-11-14T03:00:00+00:00', 'completed', [
            (1, 'Primeira aparição', 9, ['IA', ' iA ']), (2, 'Sistema', 20, ['Python']),
        ])
        self.edition('2026-11-21T02:55:00+00:00', 'draft', [(1, '<Nova aparição>', 42, ['ia', 'Python'])])
        self.edition('2026-11-21T03:00:00+00:00', 'completed', [(9, 'Ainda fora', 500, [])])

        report = build_report(Store(self.path, readonly=True), 7, today=self.today)
        self.assertEqual((report['editions'], report['previews']), (2, 1))
        self.assertEqual((report['unique_articles'], report['article_entries']), (2, 3))
        self.assertEqual(report['top_topics'], [('Python', 2), ('IA', 1)])
        self.assertEqual([period['articles'] for period in report['periods']], [2, 0, 0, 0, 0, 0, 1])
        self.assertEqual(report['top_articles'][0]['score'], 42)
        html = analytics_view(report)
        self.assertIn('&lt;Nova aparição&gt;', html)
        self.assertNotIn('PRIVATE', html)

        longer = build_report(self.store, 90, today=self.today)
        self.assertEqual(len(longer['periods']), 13)
        self.assertEqual(longer['periods'][-1]['end'], self.today)
        self.assertEqual(longer['editions'], 3)

    def test_deliveries_count_each_part_once_and_cache_handles_zero(self):
        id = self.edition('2026-11-20T20:00:00+00:00', 'partial', [], {
            'cache': {'comment_hits': 2, 'comment_misses': 4, 'post_hits': 1, 'post_misses': 3},
        })
        self.store.prepare_deliveries(id, [('telegram', 1, 'TEXT'), ('whatsapp', 1, 'TEXT')])
        self.store.set_delivery(id, 'telegram', 1, 'sending')
        self.store.set_delivery(id, 'telegram', 1, 'failed')
        self.store.set_delivery(id, 'telegram', 1, 'sending')
        self.store.set_delivery(id, 'telegram', 1, 'accepted')
        self.store.set_delivery(id, 'whatsapp', 1, 'sending')
        self.store.set_delivery(id, 'whatsapp', 1, 'uncertain')

        report = build_report(self.store, 30, today=self.today)
        self.assertEqual(report['channels']['telegram'], {'accepted': 1})
        self.assertEqual(report['channels']['whatsapp'], {'uncertain': 1})
        self.assertEqual((report['cache_hits'], report['cache_checks']), (3, 10))
        self.assertIn('50%', analytics_view(report))
        self.assertIn('30%', analytics_view(report))
        self.assertNotIn('TEXT', analytics_view(report))
        self.assertNotIn('0%', analytics_view(build_report(self.store, 7, today=date(2025, 1, 1))))
