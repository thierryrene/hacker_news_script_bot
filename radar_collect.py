"""Coleta limitada da API do Hacker News para o banco isolado do Radar."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
from datetime import datetime
import fcntl
from http.client import HTTPException
import json
from pathlib import Path
import sqlite3
import time
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, build_opener

SLOT_SECONDS = 2 * 60 * 60
FEED_LIMITS = {'newstories': 36, 'showstories': 20}
REVISIT_LIMIT = 12
REVISIT_SECONDS = 48 * 60 * 60
FETCH_SECONDS = 5
COLLECT_SECONDS = 50
MAX_BYTES = 96 * 1024
MAX_INT = 2**63 - 1
API_ROOT = 'https://hacker-news.firebaseio.com/v0'
SCHEMA = """
CREATE TABLE IF NOT EXISTS radar_observations (
    id INTEGER NOT NULL,
    slot INTEGER NOT NULL,
    title TEXT NOT NULL,
    url TEXT,
    author TEXT,
    published_at INTEGER,
    observed_at INTEGER NOT NULL,
    score INTEGER,
    comments INTEGER,
    new_position INTEGER,
    show_position INTEGER,
    PRIMARY KEY (id, slot)
);
CREATE INDEX IF NOT EXISTS radar_observations_by_time ON radar_observations(observed_at, id);
CREATE TABLE IF NOT EXISTS radar_coverage (
    feed TEXT NOT NULL,
    slot INTEGER NOT NULL,
    observed_at INTEGER NOT NULL,
    status TEXT NOT NULL,
    discovered INTEGER,
    requested INTEGER NOT NULL,
    fetched INTEGER NOT NULL,
    missing INTEGER,
    error TEXT,
    PRIMARY KEY (feed, slot)
);
CREATE INDEX IF NOT EXISTS radar_coverage_by_time ON radar_coverage(observed_at);
"""


class RadarBusyError(RuntimeError):
    """Já existe uma coleta ou análise do Radar em andamento."""


class RadarStore:
    def __init__(self, path, readonly=False):
        self.path = Path(path).resolve()
        self.readonly = readonly
        if not readonly:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with self._connection() as db:
                db.executescript(SCHEMA)

    @contextmanager
    def _connection(self):
        if self.readonly:
            if not self.path.exists():
                yield None
                return
            connection = sqlite3.connect(self.path.as_uri() + '?mode=ro', uri=True, timeout=2)
        else:
            connection = sqlite3.connect(self.path, timeout=2)
        with closing(connection) as db, db:
            db.row_factory = sqlite3.Row
            yield db

    @contextmanager
    def lock(self):
        if self.readonly:
            raise ValueError('O modo de leitura do Radar não pode adquirir a trava.')
        lock_file = self.path.with_name(self.path.name + '.lock')
        with lock_file.open('a+b') as handle:
            try:
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as error:
                raise RadarBusyError('Radar em execução.') from error
            try:
                yield
            finally:
                fcntl.flock(handle, fcntl.LOCK_UN)

    def history(self, start_timestamp, end_timestamp):
        with self._connection() as db:
            if db is None:
                return []
            rows = db.execute(
                """
                SELECT id, title, url, author, published_at, observed_at, score, comments,
                       new_position, show_position
                FROM radar_observations
                WHERE observed_at BETWEEN ? AND ?
                ORDER BY observed_at, id
                """,
                (start_timestamp, end_timestamp),
            )
            result = []
            for row in rows:
                item = dict(row)
                new = item.pop('new_position')
                show = item.pop('show_position')
                item['positions'] = {feed: position for feed, position in
                                     (('showstories', show), ('newstories', new)) if position is not None}
                item['feeds'] = list(item['positions'])
                item['feed'] = item['feeds'][0] if item['feeds'] else 'revisit'
                item['position'] = show if show is not None else new
                result.append(item)
            return result

    def coverage(self, start_timestamp, end_timestamp):
        with self._connection() as db:
            if db is None:
                return []
            return [dict(row) for row in db.execute(
                """
                SELECT feed, slot, observed_at, status, discovered, requested, fetched, missing, error
                FROM radar_coverage
                WHERE observed_at BETWEEN ? AND ?
                ORDER BY observed_at, feed
                """,
                (start_timestamp, end_timestamp),
            )]

    def _recent_ids(self, now, slot):
        with self._connection() as db:
            return [row['id'] for row in db.execute(
                """
                SELECT id FROM radar_observations
                WHERE observed_at >= ? AND observed_at < ? AND published_at >= ?
                GROUP BY id
                ORDER BY MAX(observed_at), MAX(published_at) DESC, id DESC
                """,
                (now - REVISIT_SECONDS, slot, now - REVISIT_SECONDS),
            )]

    def _record(self, observations, coverage):
        if self.readonly:
            raise ValueError('O modo de leitura do Radar não pode gravar.')
        with self._connection() as db:
            db.executemany(
                """
                INSERT INTO radar_observations (
                    id, slot, title, url, author, published_at, observed_at, score, comments,
                    new_position, show_position
                ) VALUES (
                    :id, :slot, :title, :url, :author, :published_at, :observed_at, :score, :comments,
                    :new_position, :show_position
                )
                ON CONFLICT(id, slot) DO UPDATE SET
                    new_position = COALESCE(radar_observations.new_position, excluded.new_position),
                    show_position = COALESCE(radar_observations.show_position, excluded.show_position)
                """,
                observations,
            )
            db.executemany(
                """
                INSERT INTO radar_coverage (
                    feed, slot, observed_at, status, discovered, requested, fetched, missing, error
                ) VALUES (
                    :feed, :slot, :observed_at, :status, :discovered, :requested, :fetched, :missing, :error
                )
                ON CONFLICT(feed, slot) DO UPDATE SET
                    observed_at = excluded.observed_at, status = excluded.status,
                    discovered = excluded.discovered, requested = excluded.requested,
                    fetched = excluded.fetched, missing = excluded.missing, error = excluded.error
                WHERE CASE radar_coverage.status WHEN 'ok' THEN 2 WHEN 'partial' THEN 1 ELSE 0 END
                    < CASE excluded.status WHEN 'ok' THEN 2 WHEN 'partial' THEN 1 ELSE 0 END
                   OR (radar_coverage.status = 'partial' AND excluded.status = 'partial'
                       AND excluded.fetched > radar_coverage.fetched)
                """,
                coverage,
            )


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _get_json(endpoint, deadline):
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise TimeoutError
    opener = build_opener(_NoRedirect())
    with opener.open(f'{API_ROOT}/{endpoint}.json', timeout=min(FETCH_SECONDS, remaining)) as response:
        if response.status != 200:
            raise ValueError('Resposta inválida da API.')
        data = bytearray()
        while True:
            if time.monotonic() >= deadline:
                raise TimeoutError
            chunk = response.read1(min(16 * 1024, MAX_BYTES + 1 - len(data)))
            if not chunk:
                return json.loads(data)
            data.extend(chunk)
            if len(data) > MAX_BYTES:
                raise ValueError('Resposta acima do limite.')


def _number(value, minimum=0):
    return value if type(value) is int and minimum <= value <= MAX_INT else None


def _clean(value, limit):
    if not isinstance(value, str):
        return None
    return ' '.join(value.split())[:limit] or None


def _url(value):
    if (not isinstance(value, str) or len(value) > 2048 or '\\' in value or
            any(char.isspace() or ord(char) < 32 or ord(char) == 127 for char in value)):
        return None
    try:
        parts = urlsplit(value)
        if parts.scheme in ('https', 'http') and parts.hostname and parts.username is None:
            return value
    except ValueError:
        pass
    return None


def _item(item_id, deadline):
    try:
        data = _get_json(f'item/{item_id}', deadline)
    except (OSError, HTTPException, ValueError):
        return None
    if (not isinstance(data, dict) or _number(data.get('id'), 1) != item_id or
            data.get('deleted') or data.get('dead') or data.get('type') not in ('story', 'job', 'poll')):
        return None
    title = _clean(data.get('title'), 400)
    if title is None:
        return None
    return {
        'id': item_id, 'title': title, 'url': _url(data.get('url')),
        'author': _clean(data.get('by'), 80),
        'published_at': _number(data.get('time'), 1),
        'score': _number(data.get('score'), -MAX_INT), 'comments': _number(data.get('descendants')),
    }


def _feed(name, deadline):
    try:
        rows = _get_json(name, deadline)
        if not isinstance(rows, list) or any(_number(item, 1) is None for item in rows):
            raise ValueError('Formato inválido de feed.')
    except (OSError, HTTPException, ValueError):
        return None, {}
    ranked = {}
    for index, item in enumerate(rows[:FEED_LIMITS[name]], 1):
        ranked.setdefault(item, index)
    return len(rows), ranked


def _collect_status(coverage):
    statuses = {entry['status'] for entry in coverage}
    if statuses == {'ok'}:
        return 'ok'
    if statuses == {'failed'}:
        return 'failed'
    return 'partial'


def collect(store, now=None):
    """Coleta um intervalo. O CLI mantém a trava durante coleta e análise."""
    if store.readonly:
        raise ValueError('O modo de leitura do Radar não pode coletar.')
    if isinstance(now, datetime):
        if now.tzinfo is None or now.utcoffset() is None:
            raise ValueError('Use uma data com fuso horário.')
        now = now.timestamp()
    now = int(time.time() if now is None else now)
    slot = now - now % SLOT_SECONDS
    deadline = time.monotonic() + COLLECT_SECONDS
    feeds = {}
    with ThreadPoolExecutor(max_workers=8) as workers:
        pending = {feed: workers.submit(_feed, feed, deadline) for feed in FEED_LIMITS}
        for feed, future in pending.items():
            feeds[feed] = future.result()
        item_ids = dict.fromkeys(item for _, items in feeds.values() for item in items)
        revisit = [item for item in store._recent_ids(now, slot) if item not in item_ids][:REVISIT_LIMIT]
        item_ids.update(dict.fromkeys(revisit))
        fetched = [row for row in workers.map(lambda item: _item(item, deadline), item_ids) if row is not None]
    found = {row['id'] for row in fetched}
    new = feeds['newstories'][1]
    show = feeds['showstories'][1]
    observations = [
        dict(item, slot=slot, observed_at=now, new_position=new.get(item['id']),
             show_position=show.get(item['id']))
        for item in fetched
    ]
    coverage = []
    for feed, (discovered, items) in {**feeds, 'revisit': (len(revisit), dict.fromkeys(revisit))}.items():
        saved = len(found.intersection(items))
        missing = None if discovered is None else len(items) - saved
        status = 'failed' if discovered is None else 'partial' if missing else 'ok'
        error = 'feed_unavailable' if discovered is None else 'item_unavailable' if missing else None
        coverage.append(dict(feed=feed, slot=slot, observed_at=now, status=status,
                             discovered=discovered, requested=len(items), fetched=saved,
                             missing=missing, error=error))
    store._record(observations, coverage)
    latest = store.coverage(slot, slot + SLOT_SECONDS - 1)
    primary = {row['feed']: row for row in latest if row['feed'] in FEED_LIMITS}
    return {'status': _collect_status(primary.values()), 'bucket': slot, 'slot': slot,
            'observations': len(store.history(slot, slot + SLOT_SECONDS - 1)),
            'feeds': primary}
