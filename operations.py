"""Persistent operational history, queue, and configuration for the digest."""

from contextlib import closing, contextmanager
from datetime import date, datetime, time, timedelta, timezone
import fcntl
import json
import os
from pathlib import Path
import sqlite3
from zoneinfo import ZoneInfo


DEFAULT_PATH = Path(__file__).resolve().parent / 'data' / 'operations.db'

SCHEMA = """
BEGIN;
CREATE TABLE IF NOT EXISTS runs (
    id INTEGER PRIMARY KEY,
    origin TEXT NOT NULL,
    actor TEXT NOT NULL,
    provider TEXT,
    model TEXT,
    status TEXT NOT NULL,
    started_at TEXT NOT NULL,
    finished_at TEXT,
    duration_seconds REAL,
    stats TEXT,
    error TEXT
);
CREATE TABLE IF NOT EXISTS editions (
    id INTEGER PRIMARY KEY,
    run_id INTEGER NOT NULL REFERENCES runs(id),
    content TEXT NOT NULL,
    status TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS deliveries (
    edition_id INTEGER NOT NULL REFERENCES editions(id),
    channel TEXT NOT NULL,
    part INTEGER NOT NULL,
    payload TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending',
    remote_id TEXT,
    error TEXT,
    attempts INTEGER NOT NULL DEFAULT 0,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (edition_id, channel, part)
);
CREATE INDEX IF NOT EXISTS deliveries_recent ON deliveries(channel, updated_at DESC)
    WHERE attempts > 0;
CREATE TABLE IF NOT EXISTS delivery_attempts (
    edition_id INTEGER NOT NULL,
    channel TEXT NOT NULL,
    part INTEGER NOT NULL,
    attempt INTEGER NOT NULL,
    status TEXT NOT NULL,
    started_at TEXT NOT NULL,
    finished_at TEXT,
    remote_id TEXT,
    error TEXT,
    PRIMARY KEY (edition_id, channel, part, attempt),
    FOREIGN KEY (edition_id, channel, part) REFERENCES deliveries
);
CREATE TABLE IF NOT EXISTS jobs (
    id INTEGER PRIMARY KEY,
    action TEXT NOT NULL,
    actor TEXT NOT NULL,
    args TEXT NOT NULL,
    dedupe_key TEXT UNIQUE,
    status TEXT NOT NULL DEFAULT 'queued',
    created_at TEXT NOT NULL,
    started_at TEXT,
    finished_at TEXT,
    result TEXT,
    error TEXT
);
CREATE INDEX IF NOT EXISTS jobs_queue ON jobs(status, id);
CREATE TABLE IF NOT EXISTS telegram_digest_requests (
    callback_id TEXT PRIMARY KEY,
    job_id INTEGER NOT NULL REFERENCES jobs(id),
    chat_id INTEGER,
    attempts INTEGER NOT NULL DEFAULT 0,
    retry_at TEXT,
    finished_at TEXT
);
CREATE UNIQUE INDEX IF NOT EXISTS telegram_digest_notifications_pending
    ON telegram_digest_requests(job_id) WHERE chat_id IS NOT NULL AND finished_at IS NULL;
CREATE TABLE IF NOT EXISTS config_history (
    id INTEGER PRIMARY KEY,
    config TEXT NOT NULL,
    actor TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS config_audit (
    revision INTEGER PRIMARY KEY REFERENCES config_history(id),
    origin TEXT NOT NULL,
    changes TEXT NOT NULL,
    job_id INTEGER UNIQUE REFERENCES jobs(id)
);
CREATE TABLE IF NOT EXISTS worker_state (
    id INTEGER PRIMARY KEY CHECK(id = 1),
    seen_at TEXT NOT NULL,
    projection TEXT NOT NULL
);
COMMIT;
"""


class BusyError(RuntimeError):
    """Another process holds the operational lock."""


def _now():
    return datetime.now(timezone.utc).isoformat()


def _encode(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False)


def _row(row, *json_fields):
    if row is None:
        return None
    data = dict(row)
    for field in json_fields:
        if data[field] is not None:
            data[field] = json.loads(data[field])
    return data


def _contains_editorial(value, query):
    if isinstance(value, str):
        return query in value.casefold()
    if isinstance(value, dict):
        return any(_contains_editorial(child, query) for child in value.values())
    if isinstance(value, list):
        return any(_contains_editorial(child, query) for child in value)
    return False


def _has_tag(value, tag):
    if isinstance(value, dict):
        tags = value.get('tags', [])
        if isinstance(tags, list) and any(
            isinstance(item, str) and item.casefold() == tag for item in tags
        ):
            return True
        return any(_has_tag(child, tag) for child in value.values())
    if isinstance(value, list):
        return any(_has_tag(child, tag) for child in value)
    return False


class Store:
    def __init__(self, path=None, readonly=False):
        data_dir = os.environ.get('HN_DATA_DIR')
        default = Path(data_dir) / 'operations.db' if data_dir else DEFAULT_PATH
        self.path = Path(path or os.environ.get('HN_OPERATIONS_DB') or default).resolve()
        self.readonly = readonly
        if not readonly:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with self._connection(write=True) as conn:
                conn.executescript(SCHEMA)
                conn.execute('BEGIN IMMEDIATE')
                columns = {row['name'] for row in conn.execute('PRAGMA table_info(runs)')}
                if 'config_revision' not in columns:
                    conn.execute('ALTER TABLE runs ADD COLUMN config_revision INTEGER')

    @contextmanager
    def _connection(self, write=False):
        if write:
            if self.readonly:
                raise PermissionError('Operational store is read-only')
            target = self.path.as_uri() + '?mode=rwc'
        else:
            target = self.path.as_uri() + '?mode=ro'
        try:
            connection = sqlite3.connect(target, uri=True)
        except sqlite3.OperationalError:
            if not write and not self.path.exists():
                yield None
                return
            raise
        with closing(connection) as conn, conn:
            conn.row_factory = sqlite3.Row
            conn.execute('PRAGMA foreign_keys = ON')
            if write:
                conn.execute('BEGIN IMMEDIATE')
            yield conn

    @contextmanager
    def lock(self):
        """Hold the same nonblocking lock across timer, CLI, and worker."""
        if self.readonly:
            raise PermissionError('Operational store is read-only')
        lock_path = self.path.with_name(self.path.name + '.lock')
        with lock_path.open('ab') as lock_file:
            try:
                fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as exc:
                raise BusyError('Another digest operation is running') from exc
            # Closing the descriptor releases the lock, including on errors.
            yield

    def _one(self, sql, parameters=()):
        with self._connection() as conn:
            return conn.execute(sql, parameters).fetchone() if conn else None

    def _all(self, sql, parameters=()):
        with self._connection() as conn:
            return conn.execute(sql, parameters).fetchall() if conn else []

    def begin_run(self, origin, actor, provider, model, *, config_revision=None):
        with self._connection(write=True) as conn:
            return conn.execute(
                """INSERT INTO runs(origin, actor, provider, model, status, started_at, config_revision)
                   VALUES (?, ?, ?, ?, 'running', ?, ?)""",
                (origin, actor, provider, model, _now(), config_revision),
            ).lastrowid

    def finish_run(self, run_id, status, stats=None, error=None):
        now = _now()
        with self._connection(write=True) as conn:
            conn.execute(
                """UPDATE runs SET status = ?, finished_at = ?,
                   duration_seconds = (julianday(?) - julianday(started_at)) * 86400,
                   stats = ?, error = ? WHERE id = ?""",
                (status, now, now, _encode(stats), error, run_id),
            )

    def latest_run(self):
        return _row(self._one('SELECT * FROM runs ORDER BY id DESC LIMIT 1'), 'stats')

    def latest_run_with_stats(self):
        return _row(self._one('SELECT * FROM runs WHERE stats IS NOT NULL ORDER BY id DESC LIMIT 1'), 'stats')

    def get_run(self, id):
        return _row(self._one('SELECT * FROM runs WHERE id = ?', (id,)), 'stats')

    def create_edition(self, run_id, content, status):
        with self._connection(write=True) as conn:
            return conn.execute(
                'INSERT INTO editions(run_id, content, status, created_at) VALUES (?, ?, ?, ?)',
                (run_id, _encode(content), status, _now()),
            ).lastrowid

    def get_edition(self, id):
        return _row(self._one('SELECT * FROM editions WHERE id = ?', (id,)), 'content')

    def analytics_snapshot(self, start, end):
        """Read a consistent report without delivery payloads or preview texts."""
        with self._connection() as conn:
            if conn is None:
                return [], [], []
            conn.execute('BEGIN')
            editions = [
                _row(row, 'items') for row in conn.execute(
                    """SELECT id, status, created_at, json_extract(content, '$.items') AS items
                       FROM editions WHERE created_at >= ? AND created_at < ?
                       ORDER BY created_at, id""",
                    (start, end),
                )
            ]
            deliveries = [
                dict(row) for row in conn.execute(
                    """SELECT d.channel, d.status, count(*) AS parts
                       FROM deliveries d JOIN editions e ON e.id = d.edition_id
                       WHERE e.created_at >= ? AND e.created_at < ?
                       GROUP BY d.channel, d.status""",
                    (start, end),
                )
            ]
            runs = [
                _row(row, 'cache') for row in conn.execute(
                    """SELECT status, duration_seconds, json_extract(stats, '$.cache') AS cache
                       FROM runs WHERE started_at >= ? AND started_at < ?""",
                    (start, end),
                )
            ]
            return editions, deliveries, runs

    def list_editions(self, query='', tag='', date_from='', date_to='', limit=50, *, include_model=False):
        query = query.strip().casefold()
        tag = tag.strip().casefold()
        if limit <= 0:
            return []
        brazil = ZoneInfo('America/Sao_Paulo')
        start = datetime.combine(date.fromisoformat(date_from), time.min, brazil).isoformat() if date_from else ''
        # The inclusive end date also supports date.max, which has no following date.
        end_date = date.fromisoformat(date_to) if date_to else None
        end = (datetime.combine(end_date + timedelta(days=1), time.min, brazil).isoformat()
               if end_date and end_date < date.max else '')
        with self._connection() as conn:
            if conn is None:
                return []
            rows = conn.execute(
                """SELECT e.*, r.model FROM editions e LEFT JOIN runs r ON r.id = e.run_id
                   WHERE (? = '' OR julianday(e.created_at) >= julianday(?))
                     AND (? = '' OR julianday(e.created_at) < julianday(?))
                   ORDER BY e.id DESC""",
                (start, start, end, end),
            )
            editions = []
            for row in rows:
                edition = _row(row, 'content')
                if not include_model:
                    edition.pop('model', None)
                if query and not _contains_editorial(edition['content'], query):
                    continue
                if tag and not _has_tag(edition['content'], tag):
                    continue
                editions.append(edition)
                if len(editions) == limit:
                    break
            return editions

    def set_edition_status(self, id, status):
        with self._connection(write=True) as conn:
            conn.execute('UPDATE editions SET status = ? WHERE id = ?', (status, id))

    def record_edition_destinations(self, edition_id, destinations):
        with self._connection(write=True) as conn:
            conn.execute("UPDATE editions SET content = json_set(content, '$.delivery_destinations', json(?)) WHERE id = ?",
                         (_encode(destinations), edition_id))

    def newest_accepted_edition(self):
        return _row(self._one(
            """SELECT e.* FROM editions e WHERE EXISTS (
                   SELECT 1 FROM deliveries d WHERE d.edition_id = e.id AND d.status = 'accepted'
               ) ORDER BY e.id DESC LIMIT 1"""
        ), 'content')

    def prepare_deliveries(self, edition_id, parts):
        """Persist the complete set of parts in one transaction before sending any."""
        with self._connection(write=True) as conn:
            conn.executemany(
                """INSERT INTO deliveries(edition_id, channel, part, payload, updated_at)
                   VALUES (?, ?, ?, ?, ?) ON CONFLICT(edition_id, channel, part) DO NOTHING""",
                [(edition_id, channel, part, _encode(payload), _now()) for channel, part, payload in parts],
            )

    def prepare_delivery(self, edition_id, channel, part, payload):
        key = (edition_id, channel, part)
        with self._connection(write=True) as conn:
            conn.execute(
                """INSERT INTO deliveries(edition_id, channel, part, payload, updated_at)
                   VALUES (?, ?, ?, ?, ?) ON CONFLICT(edition_id, channel, part) DO NOTHING""",
                (*key, _encode(payload), _now()),
            )
            row = conn.execute(
                'SELECT * FROM deliveries WHERE edition_id = ? AND channel = ? AND part = ?', key,
            ).fetchone()
            return _row(row, 'payload')

    def list_deliveries(self, edition_id):
        return [
            _row(row, 'payload') for row in self._all(
                'SELECT * FROM deliveries WHERE edition_id = ? ORDER BY channel, part',
                (edition_id,),
            )
        ]

    def list_delivery_attempts(self, edition_id):
        return [
            dict(row) for row in self._all(
                'SELECT * FROM delivery_attempts WHERE edition_id = ? ORDER BY channel, part, attempt',
                (edition_id,),
            )
        ]

    def latest_deliveries(self):
        """Return delivery metadata for the last attempted edition per channel."""
        return [
            dict(row) for row in self._all(
                """SELECT d.edition_id, d.channel, d.part, d.status, d.remote_id, d.error,
                          d.attempts, d.updated_at
                   FROM deliveries d
                   WHERE d.edition_id = (
                       SELECT recent.edition_id FROM deliveries recent
                       WHERE recent.channel = d.channel AND (recent.attempts > 0 OR recent.status = 'failed')
                       ORDER BY recent.updated_at DESC, recent.edition_id DESC LIMIT 1
                   )
                   ORDER BY d.channel, d.part"""
            )
        ]

    def set_delivery(self, edition_id, channel, part, status, remote_id=None, error=None):
        if status not in {'pending', 'sending', 'accepted', 'failed', 'uncertain'}:
            raise ValueError('Invalid delivery status')
        with self._connection(write=True) as conn:
            self._set_delivery(conn, (edition_id, channel, part), status, remote_id, error)

    def _set_delivery(self, conn, key, status, remote_id=None, error=None):
        row = conn.execute(
            'SELECT status, attempts FROM deliveries WHERE edition_id = ? AND channel = ? AND part = ?',
            key,
        ).fetchone()
        if row is None:
            raise KeyError(key)
        current, attempts = row
        if current == 'accepted' or (current == 'uncertain' and status != 'accepted'):
            raise ValueError(f'Cannot change a delivery marked {current}')
        if status == 'sending' and current not in {'pending', 'failed'}:
            raise ValueError(f'Cannot start a delivery marked {current}')
        if current == 'sending' and status == 'pending':
            raise ValueError('A transmission has already started')
        now = _now()
        if status == 'sending':
            attempts += 1
            conn.execute(
                """INSERT INTO delivery_attempts(edition_id, channel, part, attempt, status, started_at)
                   VALUES (?, ?, ?, ?, 'sending', ?)""",
                (*key, attempts, now),
            )
        elif current in {'sending', 'uncertain'}:
            conn.execute(
                """UPDATE delivery_attempts SET status = ?, finished_at = ?, remote_id = ?, error = ?
                   WHERE edition_id = ? AND channel = ? AND part = ? AND attempt = ?""",
                (status, now, remote_id, error, *key, attempts),
            )
        conn.execute(
            """UPDATE deliveries SET status = ?, remote_id = ?, error = ?, attempts = ?, updated_at = ?
               WHERE edition_id = ? AND channel = ? AND part = ?""",
            (status, remote_id, error, attempts, now, *key),
        )

    def enqueue(self, action, actor, args, dedupe_key=None):
        with self._connection(write=True) as conn:
            return self._enqueue(conn, action, actor, args, dedupe_key)

    def _enqueue(self, conn, action, actor, args, dedupe_key):
        cursor = conn.execute(
            """INSERT INTO jobs(action, actor, args, dedupe_key, created_at)
               VALUES (?, ?, ?, ?, ?) ON CONFLICT(dedupe_key) DO NOTHING""",
            (action, actor, _encode(args), dedupe_key, _now()),
        )
        if cursor.rowcount:
            return cursor.lastrowid
        return conn.execute('SELECT id FROM jobs WHERE dedupe_key = ?', (dedupe_key,)).fetchone()[0]

    def enqueue_telegram_digest(self, chat_id, user_id, callback_id, *, fingerprint=None):
        dedupe_key = f'telegram_digest:{callback_id}'
        with self._connection(write=True) as conn:
            duplicate = conn.execute(
                'SELECT job_id FROM telegram_digest_requests WHERE callback_id = ?', (callback_id,),
            ).fetchone()
            if duplicate:
                return duplicate['job_id'], False

            active = conn.execute(
                """SELECT id FROM jobs WHERE action = 'telegram_digest'
                   AND status IN ('queued', 'running') ORDER BY id LIMIT 1""",
            ).fetchone()
            job_id = active['id'] if active else self._enqueue(
                conn, 'telegram_digest', f'telegram:{user_id}',
                {'fingerprint': fingerprint} if fingerprint is not None else {}, dedupe_key,
            )
            conn.execute(
                'INSERT INTO telegram_digest_requests(callback_id, job_id, chat_id) VALUES (?, ?, ?)',
                (callback_id, job_id, None if active else chat_id),
            )
            return job_id, active is None

    def next_telegram_notification(self):
        return _row(self._one(
            """SELECT j.id, j.status, j.result, n.chat_id, n.attempts
               FROM telegram_digest_requests n JOIN jobs j ON j.id = n.job_id
               WHERE n.chat_id IS NOT NULL AND n.finished_at IS NULL
                 AND (n.retry_at IS NULL OR n.retry_at <= ?)
                 AND j.finished_at IS NOT NULL
               ORDER BY n.job_id LIMIT 1""",
            (_now(),),
        ), 'result')

    def finish_telegram_notification(self, job_id, *, retry_after=None):
        now = datetime.now(timezone.utc)
        retry_at = (now + timedelta(seconds=retry_after)).isoformat() if retry_after else None
        with self._connection(write=True) as conn:
            conn.execute(
                """UPDATE telegram_digest_requests
                   SET attempts = attempts + 1, retry_at = ?, finished_at = ?
                   WHERE job_id = ? AND chat_id IS NOT NULL AND finished_at IS NULL""",
                (retry_at, None if retry_at else now.isoformat(), job_id),
            )

    def claim_job(self):
        with self._connection(write=True) as conn:
            row = conn.execute("SELECT id FROM jobs WHERE status = 'queued' ORDER BY id LIMIT 1").fetchone()
            if row is None:
                return None
            conn.execute(
                "UPDATE jobs SET status = 'running', started_at = ? WHERE id = ?", (_now(), row['id']),
            )
            return _row(conn.execute('SELECT * FROM jobs WHERE id = ?', (row['id'],)).fetchone(), 'args', 'result')

    def finish_job(self, id, status, result=None, error=None):
        with self._connection(write=True) as conn:
            conn.execute(
                "UPDATE jobs SET status = ?, finished_at = ?, result = ?, error = ? WHERE id = ? AND status = 'running'",
                (status, _now(), _encode(result), error, id),
            )

    def list_jobs(self, limit=20):
        return [
            _row(row, 'args', 'result')
            for row in self._all('SELECT * FROM jobs ORDER BY id DESC LIMIT ?', (max(0, limit),))
        ]

    def get_settings_job(self, id):
        job = _row(self._one(
            "SELECT id, status, error, args, result, actor FROM jobs WHERE id = ? AND action = 'settings'",
            (id,),
        ), 'args', 'result')
        if job is not None:
            job['config'] = job['args'].get('config', job['args'].get('changes'))
        return job

    def recover_orphans(self):
        """Recover operations left in progress. Caller must hold the lock."""
        with self._connection(write=True) as conn:
            deliveries = conn.execute(
                "SELECT edition_id, channel, part FROM deliveries WHERE status = 'sending'",
            ).fetchall()
            for delivery in deliveries:
                self._set_delivery(conn, tuple(delivery), 'uncertain', error='interrupted')
            now = _now()
            conn.execute(
                """UPDATE editions SET status = CASE
                   WHEN EXISTS(SELECT 1 FROM deliveries d WHERE d.edition_id = editions.id AND d.status = 'uncertain')
                       THEN 'uncertain'
                   WHEN EXISTS(SELECT 1 FROM deliveries d WHERE d.edition_id = editions.id AND d.status = 'accepted')
                        AND NOT EXISTS(SELECT 1 FROM deliveries d WHERE d.edition_id = editions.id AND d.status != 'accepted')
                       THEN 'completed'
                   WHEN EXISTS(SELECT 1 FROM deliveries d WHERE d.edition_id = editions.id AND d.status = 'accepted')
                       THEN 'partial'
                   ELSE 'interrupted' END WHERE status = 'publishing'""",
            )
            # A configuration update and the completed job commit together.
            # Replaying a claimed settings request is safe after a crash.
            retried = conn.execute(
                "UPDATE jobs SET status = 'queued', started_at = NULL "
                "WHERE action = 'settings' AND status = 'running'"
            ).rowcount
            jobs = conn.execute(
                """UPDATE jobs SET status = 'uncertain', finished_at = ?, error = 'interrupted'
                   WHERE status = 'running'""",
                (now,),
            ).rowcount
            runs = conn.execute(
                """UPDATE runs SET status = 'interrupted', finished_at = ?, error = 'interrupted',
                   duration_seconds = (julianday(?) - julianday(started_at)) * 86400
                   WHERE status = 'running'""",
                (now, now),
            ).rowcount
            return {'deliveries': len(deliveries), 'jobs': jobs + retried, 'runs': runs}

    def get_config(self):
        row = self._one('SELECT config FROM config_history ORDER BY id DESC LIMIT 1')
        return json.loads(row['config']) if row else {}

    def save_config(self, config, actor):
        if not isinstance(config, dict):
            raise ValueError('Configuration must be an object')
        with self._connection(write=True) as conn:
            conn.execute(
                'INSERT INTO config_history(config, actor, created_at) VALUES (?, ?, ?)',
                (_encode(config), actor, _now()),
            )
        return config


    def latest_config_record(self):
        if not self._one("SELECT 1 FROM sqlite_master WHERE type='table' AND name='config_audit'"):
            return _row(self._one(
                'SELECT h.*, 0 AS initialized FROM config_history h ORDER BY id DESC LIMIT 1'
            ), 'config')
        return _row(self._one(
            """SELECT h.*, a.revision IS NOT NULL AS initialized FROM config_history h
               LEFT JOIN config_audit a ON a.revision=h.id ORDER BY h.id DESC LIMIT 1"""
        ), 'config')

    def config_revisions(self, limit=20):
        if not self._one("SELECT 1 FROM sqlite_master WHERE type='table' AND name='config_audit'"):
            rows = self._all(
                "SELECT id AS revision, actor, created_at, config, 'legacy' AS origin, "
                "NULL AS job_id, '{}' AS changes FROM config_history ORDER BY id DESC LIMIT ?", (limit,),
            )
        else:
            rows = self._all(
                """SELECT h.id AS revision, h.actor, h.created_at, h.config, COALESCE(a.origin,'legacy') AS origin,
                          a.job_id, COALESCE(a.changes,'{}') AS changes FROM config_history h
                   LEFT JOIN config_audit a ON a.revision=h.id ORDER BY h.id DESC LIMIT ?""", (limit,),
            )
        return [_row(row, 'config', 'changes') for row in rows]

    def worker_state(self):
        if not self._one("SELECT 1 FROM sqlite_master WHERE type='table' AND name='worker_state'"):
            return None
        row = _row(self._one('SELECT seen_at, projection FROM worker_state WHERE id=1'), 'projection')
        return {'seen_at': row['seen_at'], **row['projection']} if row else None

    def observe_worker(self, projection):
        with self._connection(write=True) as conn:
            conn.execute(
                """INSERT INTO worker_state(id, seen_at, projection) VALUES(1, ?, ?)
                   ON CONFLICT(id) DO UPDATE SET seen_at=excluded.seen_at, projection=excluded.projection""",
                (_now(), _encode(projection)),
            )

    def initialize_config(self, defaults):
        """Only the host knows the legacy JSON and process defaults."""
        with self._connection(write=True) as conn:
            latest = _row(conn.execute('SELECT id, config FROM config_history ORDER BY id DESC LIMIT 1').fetchone(), 'config')
            values = {**defaults, **(latest['config'] if latest else {})}
            if (latest and set(defaults).issubset(latest['config']) and conn.execute(
                    'SELECT 1 FROM config_audit WHERE revision=?', (latest['id'],)).fetchone()):
                return {'revision': latest['id'], 'config': values, 'initialized': True}
            revision = latest['id'] + 1 if latest else 0
            conn.execute(
                'INSERT INTO config_history(id, actor, created_at, config) VALUES(?, ?, ?, ?)',
                (revision, 'worker', _now(), _encode(values)),
            )
            conn.execute(
                "INSERT INTO config_audit(revision, origin, changes) VALUES(?, 'migration', '{}')", (revision,),
            )
            return {'revision': revision, 'config': values, 'initialized': True}

    def apply_config_job(self, job, defaults, validate):
        """Validate against the current revision, audit and finish the job in a single transaction."""
        args = job['args']
        with self._connection(write=True) as conn:
            state = conn.execute('SELECT status, result FROM jobs WHERE id=?', (job['id'],)).fetchone()
            if state['status'] == 'completed':
                return json.loads(state['result'])
            if state['status'] != 'running':
                raise ValueError('Solicitação fora de execução.')
            row = conn.execute('SELECT id, config FROM config_history ORDER BY id DESC LIMIT 1').fetchone()
            current = {**defaults, **json.loads(row['config'])}
            if 'config' in args:  # A producer from before the migration.
                changes = args['config']
                origin = 'legacy'
            else:
                if args['expected_revision'] != row['id']:
                    raise ValueError(f"Conflito de revisão. Revisão aplicada {row['id']}. Recarregue os valores.")
                changes = args['changes']
                origin = args['origin']
                if args.get('restore_revision') is not None:
                    previous = conn.execute(
                        'SELECT config FROM config_history WHERE id=?', (args['restore_revision'],),
                    ).fetchone()
                    if not previous:
                        raise ValueError('Revisão de restauração desconhecida.')
                    changes = {**defaults, **json.loads(previous['config'])}
            if not isinstance(changes, dict) or set(changes) - set(defaults):
                raise ValueError('Campos de configuração inválidos.')
            values = validate({**current, **changes}, changes)
            changes = {key: {'before': current.get(key), 'after': value}
                       for key, value in values.items() if current.get(key) != value}
            now = _now()
            revision = conn.execute(
                'INSERT INTO config_history(config, actor, created_at) VALUES(?, ?, ?)',
                (_encode(values), job['actor'], now),
            ).lastrowid
            conn.execute('INSERT INTO config_audit VALUES(?, ?, ?, ?)',
                         (revision, origin, _encode(changes), job['id']))
            result = {'status': 'completed', 'revision': revision}
            conn.execute("UPDATE jobs SET status='completed', finished_at=?, result=? WHERE id=?",
                         (now, _encode(result), job['id']))
            return result
