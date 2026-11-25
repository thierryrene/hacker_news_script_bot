"""Reserva no host cada data da agenda e publica o estado observado pelo painel."""

from datetime import datetime, time, timedelta, timezone
import json
from zoneinfo import ZoneInfo

from operations import BusyError, Store

UTC = timezone.utc
RECOVERY = timedelta(minutes=60)
FIELDS = ('schedule_days', 'schedule_time', 'schedule_timezone', 'schedule_paused')


def _slot(config, day):
    zone = ZoneInfo(config['schedule_timezone'])
    candidate = datetime.combine(day, time.fromisoformat(config['schedule_time']), zone)
    return candidate if day.isoweekday() in config['schedule_days'] else None


def _exists(slot):
    return slot.astimezone(UTC).astimezone(slot.tzinfo).replace(tzinfo=None) == slot.replace(tzinfo=None)


def next_slot(config, now, *, reserved_day=None):
    if config['schedule_paused']:
        return None
    day = now.astimezone(ZoneInfo(config['schedule_timezone'])).date()
    for offset in range(15):
        slot = _slot(config, day + timedelta(days=offset))
        if slot and slot.date() != reserved_day and _exists(slot) and slot.astimezone(UTC) > now:
            return slot
    return None


def _schema(conn):
    conn.execute("""CREATE TABLE IF NOT EXISTS digest_scheduler (
        singleton INTEGER PRIMARY KEY CHECK(singleton=1), checked_at TEXT NOT NULL,
        revision INTEGER NOT NULL, timezone TEXT NOT NULL, next_run TEXT)""")
    conn.execute("""CREATE TABLE IF NOT EXISTS digest_occurrences (
        day TEXT NOT NULL, scheduled_at TEXT PRIMARY KEY, revision INTEGER NOT NULL,
        job_id INTEGER REFERENCES jobs(id), reason TEXT)""")
    conn.execute('''CREATE UNIQUE INDEX IF NOT EXISTS digest_reserved_day ON digest_occurrences(day)
                    WHERE job_id IS NOT NULL''')


def read_status(store):
    with store._connection() as conn:
        if conn is None or not conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='digest_scheduler'"
        ).fetchone():
            return {}
        row = conn.execute('SELECT * FROM digest_scheduler WHERE singleton=1').fetchone()
        if row is None:
            return {}
        last = conn.execute("""SELECT o.*, j.status AS job_status, j.result, j.error
            FROM digest_occurrences o LEFT JOIN jobs j ON j.id=o.job_id
            ORDER BY o.scheduled_at DESC LIMIT 1""").fetchone()
        occ = dict(last) if last else None
        if occ and occ['result']:
            occ['result'] = json.loads(occ['result'])
        return {**dict(row), 'last_occurrence': occ}


def _last_schedule_change(store, old_revision, revision):
    if old_revision == revision:
        return None
    for item in store.config_revisions(limit=max(1, revision - old_revision + 1)):
        if item['revision'] <= old_revision:
            break
        if any(key in item['changes'] for key in FIELDS):
            return datetime.fromisoformat(item['created_at'])
    return None


def tick(store, *, now=None):
    from runtime_config import migrate_config

    now = (now or datetime.now(UTC)).astimezone(UTC)
    try:
        with store.lock():
            snapshot = migrate_config(store)
            cfg, rev = snapshot['config'], snapshot['revision']
            previous = read_status(store)
            changed = _last_schedule_change(store, previous['revision'], rev) if previous else None
            zone = ZoneInfo(cfg['schedule_timezone'])
            # At activation only the current minute is eligible for automatic delivery.
            since = datetime.fromisoformat(previous['checked_at']) if previous else now.replace(second=0, microsecond=0)
            effective = max(since, changed) if changed else since
            start_day = since.astimezone(zone).date()
            today = now.astimezone(zone).date()
            with store._connection(write=True) as conn:
                _schema(conn)
                for offset in range((today - start_day).days + 1):
                    day = start_day + timedelta(days=offset)
                    slot = _slot(cfg, day)
                    if slot is None:
                        continue
                    instant = slot.astimezone(UTC)
                    if instant > now:
                        continue
                    stamp = instant.isoformat()
                    if cfg['schedule_paused']:
                        reason = 'Agenda pausada.'
                    elif not _exists(slot):
                        reason = 'Horário local inexistente.'
                    elif instant < effective and (changed or not previous):
                        reason = 'Horário anterior à ativação desta agenda.'
                    elif now - instant > RECOVERY:
                        reason = 'Janela de recuperação encerrada.'
                    else:
                        reason = None
                    if reason is None and conn.execute(
                        'SELECT 1 FROM digest_occurrences WHERE day=? AND job_id IS NOT NULL', (day.isoformat(),)
                    ).fetchone():
                        reason = 'Já existe uma reserva para esta data local.'
                    inserted = conn.execute("""INSERT OR IGNORE INTO digest_occurrences
                        (day,scheduled_at,revision,reason) VALUES(?,?,?,?)""",
                        (day.isoformat(), stamp, rev, reason))
                    if inserted.rowcount and reason is None:
                        job_id = store._enqueue(conn, 'scheduled_digest', 'agenda',
                                                {'scheduled_at': stamp, 'revision': rev},
                                                'schedule:' + stamp)
                        conn.execute('UPDATE digest_occurrences SET job_id=? WHERE scheduled_at=?',
                                     (job_id, stamp))
                reserved = conn.execute('SELECT 1 FROM digest_occurrences WHERE day=? AND job_id IS NOT NULL',
                                        (today.isoformat(),)).fetchone()
                following = next_slot(cfg, now, reserved_day=today if reserved else None)
                conn.execute("""INSERT OR REPLACE INTO digest_scheduler
                    (singleton,checked_at,revision,timezone,next_run) VALUES(1,?,?,?,?)""",
                    (now.isoformat(), rev, cfg['schedule_timezone'], following.isoformat() if following else None))
    except BusyError:
        return 'busy'
    return 'checked'


def execute_reserved(store, job, run_digest, *, now=None):
    from runtime_config import snapshot

    now = (now or datetime.now(UTC)).astimezone(UTC)
    row = store._one('SELECT * FROM digest_occurrences WHERE job_id=?', (job['id'],))
    if row is None:
        raise ValueError('Reserva da agenda ausente.')
    state = snapshot(store)
    instant = datetime.fromisoformat(row['scheduled_at'])
    if state['config']['schedule_paused'] or _last_schedule_change(store, row['revision'], state['revision']):
        reason = 'Agenda alterada após a reserva.'
    elif now - instant > RECOVERY or now < instant:
        reason = 'Ocorrência fora da janela de recuperação.'
    else:
        return run_digest(store, 'scheduled', job['actor'], False)
    with store._connection(write=True) as conn:
        conn.execute('UPDATE digest_occurrences SET reason=? WHERE job_id=?', (reason, job['id']))
    return {'status': 'skipped', 'reason': reason}


if __name__ == '__main__':
    tick(Store())
