"""Verifica a coleta em SQLite isolado, com respostas do HN simuladas."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from radar_collect import FEED_LIMITS, REVISIT_LIMIT, SLOT_SECONDS, RadarBusyError, RadarStore, collect

NOW = 2_000_000_000


def item(item_id, **overrides):
    return {
        'id': item_id, 'type': 'story', 'title': f'Post {item_id}',
        'url': f'https://example.org/{item_id}', 'time': NOW - 120,
        'score': 8, 'descendants': 3, 'by': 'autora', **overrides,
    }


class RadarCollectTest(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / 'radar.db'
        self.store = RadarStore(self.path)

    def collect(self, results, now=NOW):
        def response(endpoint, _):
            result = results.get(endpoint)
            if isinstance(result, Exception):
                raise result
            return result

        with self.store.lock(), patch('radar_collect._get_json', side_effect=response) as mocked:
            summary = collect(self.store, now)
        return summary, [call.args[0] for call in mocked.call_args_list]

    def test_overlapping_feeds_share_snapshot_and_retry_does_not_duplicate(self):
        results = {
            'newstories': [10, 11], 'showstories': [11],
            'item/10': item(10, score=0, descendants=None), 'item/11': item(11),
        }
        first, calls = self.collect(results)
        second, _ = self.collect(results, NOW + 17)
        self.assertEqual(first['status'], 'ok')
        self.assertEqual(first['observations'], second['observations'])
        self.assertEqual(calls.count('item/11'), 1)
        history = RadarStore(self.path, readonly=True).history(NOW, NOW + 17)
        self.assertEqual(len(history), 2)
        self.assertEqual(history[0]['score'], 0)
        self.assertIsNone(history[0]['comments'])
        self.assertEqual(history[1]['feeds'], ['showstories', 'newstories'])
        self.assertEqual(history[1]['position'], 1)
        self.assertEqual(history[1]['author'], 'autora')

    def test_records_unavailable_feed_and_item_without_faking_zero_and_recovers(self):
        failing = {
            'newstories': TimeoutError(), 'showstories': [10, 11], 'item/10': item(10),
        }
        summary, _ = self.collect(failing)
        self.assertEqual(summary['status'], 'partial')
        feed = summary['feeds']['newstories']
        self.assertEqual(feed['status'], 'failed')
        self.assertIsNone(feed['discovered'])
        self.assertIsNone(feed['missing'])
        self.assertEqual(summary['feeds']['showstories']['missing'], 1)
        self.assertEqual(summary['observations'], 1)

        ok = {**failing, 'newstories': [12], 'item/11': item(11), 'item/12': item(12)}
        summary, _ = self.collect(ok, NOW + 30)
        self.assertEqual(summary['status'], 'ok')
        self.assertEqual(summary['observations'], 3)
        self.assertEqual(summary['feeds']['showstories']['missing'], 0)

    def test_revisits_bounded_and_preserves_feed_positions(self):
        ids = list(range(10, 90))
        data = {f'item/{id_}': item(id_) for id_ in ids}
        initial, calls = self.collect(
            {**data, 'newstories': ids, 'showstories': ids[-20:]},
        )
        self.assertEqual(initial['observations'], sum(FEED_LIMITS.values()))
        self.assertEqual(initial['feeds']['newstories']['discovered'], len(ids))
        self.assertEqual(calls.count('item/46'), 0)

        next_at = NOW + SLOT_SECONDS
        with_counts = {key: {**value, 'score': 25, 'descendants': 7} for key, value in data.items()}
        summary, calls = self.collect(
            {**with_counts, 'newstories': [], 'showstories': []}, next_at,
        )
        self.assertEqual(summary['observations'], REVISIT_LIMIT)
        self.assertEqual(sum(call.startswith('item/') for call in calls), REVISIT_LIMIT)
        observations = self.store.history(next_at, next_at)
        self.assertTrue(all(row['position'] is None and row['feed'] == 'revisit' for row in observations))
        self.assertTrue(all(row['score'] == 25 and row['comments'] == 7 for row in observations))

    def test_readonly_and_lock_do_not_write(self):
        with self.store.lock():
            with self.assertRaises(RadarBusyError), self.store.lock():
                self.fail('A trava concorrente foi adquirida.')
        nonexistent = self.path.with_name('absent.db')
        reader = RadarStore(nonexistent, readonly=True)
        self.assertEqual(reader.history(0, NOW), [])
        self.assertEqual(reader.coverage(0, NOW), [])
        self.assertFalse(nonexistent.exists())


if __name__ == '__main__':
    unittest.main()
