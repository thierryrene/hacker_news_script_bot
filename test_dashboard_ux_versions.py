import re
import unittest
from datetime import date
from html import unescape

import test_dashboard
from dashboard_radar_changes import append_version, changes_since


class UXVersionsTest(unittest.TestCase):
    def test_prior_radar_snapshot_tracks_only_new_sources_and_changes(self):
        old = {'id': 'ia', 'title': 'IA', 'status': 'emerging', 'sources': [{'id': 1}]}
        new = {**old, 'status': 'watching', 'sources': [{'id': 1}, {'id': 2}]}
        prior = append_version([], {'generated_at': 20, 'signals': [old]})
        self.assertIsNone(changes_since(prior, [new], 0))
        delta, = changes_since(prior, [new], 20)
        self.assertEqual(delta['new_sources'], 1)
        self.assertEqual(delta['previous_status'], 'emerging')
        self.assertEqual(delta['status'], 'watching')

    def test_markdown_download_stays_bound_to_reviewed_preview(self):
        harness = test_dashboard.DashboardTest()
        harness.setUp()
        report = {'days': 7, 'start': date(2026, 11, 17), 'end': date(2026, 11, 23),
                  'posts': 1, 'editions': 1, 'comparable': False, 'topics': [],
                  'growing': None, 'signal': None, 'headlines': [
                      {'id': 1, 'edition_id': 1, 'title': 'Original'}]}
        harness.backend.editorial = lambda days: report
        response = harness.request('/newsletter')
        path = unescape(re.search(r'href="(/newsletter\.md[^"]+)"', response['body']).group(1))
        report['headlines'][0]['title'] = 'Atualizado'
        export = harness.request(path)
        self.assertIn('Original', export['body'])
        self.assertNotIn('Atualizado', export['body'])
        self.assertEqual(harness.request(path, auth=False)['status'], 401)
