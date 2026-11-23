from datetime import date, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from dashboard_editorial import build_editorial, markdown_draft
from dashboard_backend import DashboardBackend
from operations import Store
import test_dashboard


class EditorialRouteTests(unittest.TestCase):
    def test_preview_and_export_require_auth_and_limit_periods(self):
        harness = test_dashboard.DashboardTest()
        harness.setUp()
        with TemporaryDirectory() as directory:
            db = Path(directory) / 'operations.db'
            harness.backend.editorial = DashboardBackend(path=db).editorial
            self.assertEqual(harness.request('/newsletter.md', auth=False)['status'], 401)
            self.assertEqual(harness.request('/newsletter?dias=90')['status'], 400)
            self.assertIn('Não há notícias', harness.request('/newsletter')['body'])
            download = harness.request('/newsletter.md?dias=14')
            self.assertEqual(download['status'], 200)
            self.assertIn('attachment', download['headers']['Content-Disposition'])
            self.assertIn('Rascunho editorial', download['body'])
            self.assertFalse(db.exists())


class EditorialReportTests(unittest.TestCase):
    def test_matches_windows_dedupes_news_and_preserves_sources(self):
        today = date(2026, 11, 23)
        with TemporaryDirectory() as directory:
            store = Store(Path(directory) / 'operations.db')
            for index, offset in enumerate((10, 9, 8, 2, 1, 0)):
                day = today - timedelta(days=offset)
                tag = 'Infra' if index >= 3 else 'Software'
                posts = [
                    {'post': {'id': index * 10 + j + 10, 'title': '<Teste>',
                              'score': j}, 'summary': {'tags': [tag, tag.lower()]}}
                    for j in range(5)
                ]
                if index == 5:
                    posts.append({'post': {'id': 10 + 3 * 10, 'title': 'Repetido'},
                                  'summary': {'tags': [tag]}})
                with patch('operations._now', return_value=f'{day}T11:00:00+00:00'):
                    run = store.begin_run('scheduled', 'test', 'gemini', 'flash')
                    store.create_edition(run, {'items': posts}, 'partial')
            story = {'id': 's', 'title': 'Infra', 'sources': [{'id': 12, 'title': '[Fonte]'}]}
            report = build_editorial(store, 7, {'weekly': ['s'], 'signals': [story]}, today=today)
        self.assertEqual((report['posts'], report['older_posts']), (15, 15))
        self.assertEqual(report['growing']['delta'], 100)
        self.assertEqual(report['growing']['count'], 15)
        self.assertEqual(len(report['headlines']), 3)
        self.assertIn('news.ycombinator.com/item?id=12', markdown_draft(report))
        self.assertNotIn('<Teste>', markdown_draft(report))
