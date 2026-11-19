"""Resume o piloto lendo o relatório do Radar e o histórico do digest."""

import argparse
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
from statistics import median

from operations import Store


def evaluate(store, report, today, days):
    start = today - timedelta(days=days)
    editions, deliveries, runs = store.analytics_snapshot(start.isoformat(), today.isoformat())
    first_digest = {}
    for edition in editions:
        if edition['status'] in ('draft', 'draft_degraded'):
            continue
        seen = datetime.fromisoformat(edition['created_at']).timestamp()
        for article in edition.get('items') or []:
            post_id = (article.get('post') or {}).get('id')
            if isinstance(post_id, int):
                first_digest.setdefault(post_id, seen)
    leads = []
    signals = report.get('signals', [])
    for signal in signals:
        if signal.get('last_seen', 0) < start.timestamp():
            continue
        first_radar = signal.get('first_seen')
        matches = [first_digest[src['id']] for src in signal['sources'] if src['id'] in first_digest]
        if first_radar is not None and matches:
            # Este tempo mede antecedência da observação, não da publicação do relatório.
            leads.append((min(matches) - first_radar) / 3600)
    coverage = [c for c in report.get('coverage', []) if c['observed_at'] >= start.timestamp()]
    durations = sorted(run['duration_seconds'] for run in runs if run['duration_seconds'] is not None)
    return {
        'period_days': days,
        'digest_runs': len(runs),
        'digest_duration_median_s': round(median(durations), 1) if durations else None,
        'digest_accepted_parts': sum(row['parts'] for row in deliveries if row['status'] == 'accepted'),
        'digest_unaccepted_parts': sum(row['parts'] for row in deliveries if row['status'] != 'accepted'),
        'radar_ok_checks': sum(row['status'] == 'ok' for row in coverage),
        'radar_partial_checks': sum(row['status'] == 'partial' for row in coverage),
        'radar_failed_checks': sum(row['status'] == 'failed' for row in coverage),
        'signals_with_overlap': len(leads),
        'signals_observed_before_digest': sum(lead > 0 for lead in leads),
        'overlap_lead_median_hours': round(median(leads), 1) if leads else None,
    }


def main():
    p = argparse.ArgumentParser()
    p.add_argument('--operations', type=Path, required=True)
    p.add_argument('--report', type=Path, required=True)
    p.add_argument('--days', type=int, choices=(7, 30, 90), default=7)
    args = p.parse_args()
    report = json.loads(args.report.read_text()) if args.report.exists() else {}
    print(json.dumps(evaluate(Store(args.operations, readonly=True), report, datetime.now(timezone.utc),
                              args.days), ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
