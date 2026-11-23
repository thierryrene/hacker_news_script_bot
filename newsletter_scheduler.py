"""Prepare scheduled drafts. This process has no mail sender or network access."""
import argparse
from datetime import datetime, timezone

from dashboard_backend import DashboardBackend
from dashboard_editorial import build_editorial
from newsletter_studio import Studio, due_slot, seed_edition
from operations import Store


def run_due(studio, editorial, now):
    count = 0
    for series in studio.series():
        planned = due_slot(series, now)
        if planned is None:
            continue
        slot = planned.isoformat()
        if studio.has_slot(series['id'], slot):
            continue
        config = series['config']
        report = editorial(config['days'], planned.date())
        if not report['posts']:
            continue
        _, created = studio.create(seed_edition(report, config), 'agenda de newsletter',
                                   series_id=series['id'], slot=slot, series_revision=series['version'])
        count += int(created)
    return count


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--state', required=True)
    parser.add_argument('--operations', required=True)
    parser.add_argument('--radar', required=True)
    args = parser.parse_args()
    studio = Studio(args.state)
    studio.initialize()
    backend = DashboardBackend(path=args.operations, radar_directory=args.radar)
    store = Store(args.operations, readonly=True)
    now = datetime.now(timezone.utc)
    count = run_due(studio, lambda days, today: build_editorial(store, days, backend.radar(7, ''), today=today), now)
    if count:
        print(f'{count} rascunho(s) de newsletter criado(s).')


if __name__ == '__main__':
    main()
