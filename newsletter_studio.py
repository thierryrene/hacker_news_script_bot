"""Drafts and reusable series for the private newsletter workspace."""

from contextlib import closing, contextmanager
from datetime import datetime, time, timedelta, timezone
from email.message import EmailMessage
from html import escape
import json
import re
import sqlite3
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

BRASILIA = ZoneInfo('America/Sao_Paulo')
BLOCK_TYPES = {'text': 'Texto', 'story': 'Leitura com fonte', 'radar': 'Sinal do Radar', 'cta': 'Chamada para ação'}
TEMPLATES = {'briefing': 'Briefing com leituras', 'radar': 'Análise com Radar em destaque'}
STATES = {'draft': 'Rascunho', 'review': 'Em revisão', 'ready': 'Pronta para exportar'}
MAX_BLOCKS = 12
SCHEMA = '''
CREATE TABLE IF NOT EXISTS newsletter_series (
 id INTEGER PRIMARY KEY, config TEXT NOT NULL, since TEXT NOT NULL, version INTEGER NOT NULL DEFAULT 1,
 request_key TEXT UNIQUE);
CREATE TABLE IF NOT EXISTS newsletter_editions (
 id INTEGER PRIMARY KEY, series_id INTEGER REFERENCES newsletter_series(id), slot TEXT,
 created_at TEXT NOT NULL, request_key TEXT UNIQUE, UNIQUE(series_id, slot));
CREATE TABLE IF NOT EXISTS newsletter_revisions (
 edition_id INTEGER NOT NULL REFERENCES newsletter_editions(id), revision INTEGER NOT NULL,
 created_at TEXT NOT NULL, actor TEXT NOT NULL, state TEXT NOT NULL, payload TEXT NOT NULL,
 PRIMARY KEY(edition_id, revision));
'''
KEY = re.compile(r'[A-Za-z0-9_-]{16,80}\Z')


class StaleEdit(ValueError):
    pass


def _now():
    return datetime.now(timezone.utc).isoformat()


def _encode(value):
    return json.dumps(value, ensure_ascii=False)


def _decode(row, key):
    if row is None:
        return None
    result = dict(row)
    result[key] = json.loads(result[key])
    return result


def _text(value, limit, label, *, multiline=False):
    value = str(value or '').strip().replace('\r\n', '\n').replace('\r', '\n')
    if len(value) > limit or any(ord(c) < 32 and c not in ('\n\t' if multiline else '') for c in value):
        raise ValueError(f'{label} deve ter até {limit} caracteres e texto válido.')
    return value


def public_url(value):
    url = str(value or '').strip()
    if not url or len(url) > 2048 or any(c.isspace() or ord(c) < 32 for c in url) or '\\' in url:
        return ''
    try:
        parsed = urlsplit(url)
        if parsed.scheme in ('http', 'https') and parsed.hostname and parsed.username is None and parsed.password is None:
            return url
    except ValueError:
        pass
    return ''


def _line(value, limit):
    return ' '.join(str(value or '').split())[:limit]


def blank_block(kind='text'):
    return {'kind': kind, 'heading': '', 'body': '', 'link': '', 'label': ''}


def validate_edition(data):
    if len(data['blocks']) > MAX_BLOCKS:
        raise ValueError(f'Use até {MAX_BLOCKS} blocos por edição.')
    payload = {
        'subject': _text(data['subject'], 120, 'Assunto'),
        'preheader': _text(data['preheader'], 160, 'Preheader'),
        'brand': _text(data['brand'], 60, 'Nome da newsletter'),
        'footer': _text(data['footer'], 500, 'Rodapé', multiline=True),
        'blocks': [],
    }
    for block in data['blocks']:
        kind = block['kind']
        if kind not in BLOCK_TYPES:
            raise ValueError('Tipo de bloco inválido.')
        link = public_url(block['link'])
        if block['link'].strip() and not link:
            raise ValueError('Use um link http ou https válido, sem credenciais.')
        payload['blocks'].append({'kind': kind, 'link': link,
            'heading': _text(block['heading'], 140, 'Título do bloco'),
            'body': _text(block['body'], 2400, 'Texto do bloco', multiline=True),
            'label': _text(block['label'], 60, 'Texto do link'),
        })
    return payload


def review_issues(payload):
    issues = []
    if not payload['brand']:
        issues.append('Preencha o nome da newsletter.')
    if not payload['subject']:
        issues.append('Preencha o assunto.')
    if not payload['preheader']:
        issues.append('Preencha o preheader.')
    if not any(block['body'] for block in payload['blocks']):
        issues.append('Inclua ao menos um bloco com texto.')
    for i, block in enumerate(payload['blocks'], 1):
        if block['kind'] in ('cta', 'story', 'radar') and (not block['link'] or not block['label']):
            issues.append(f'Inclua um endereço e um texto de link no bloco {i}.')
        if not any(block[key] for key in ('heading', 'body', 'link')):
            issues.append(f'Preencha ou remova o bloco vazio {i}.')
    return issues


def validate_series(form):
    name = _text(form['name'], 65, 'Nome da série')
    if not name:
        raise ValueError('Preencha o nome da série.')
    cadence, template = form['cadence'], form['template']
    if cadence not in ('daily', 'weekly') or template not in TEMPLATES:
        raise ValueError('Escolha uma frequência e uma estrutura válidas.')
    if form['days'] not in ('7', '14', '30') or form['weekday'] not in tuple(map(str, range(7))):
        raise ValueError('Escolha o dia e o recorte da curadoria.')
    match = re.fullmatch(r'(\d{2}):(\d{2})', form['hour'])
    if not match or int(match[1]) >= 24 or int(match[2]) >= 60:
        raise ValueError('Informe um horário válido em Brasília.')
    cta_label = _text(form.get('cta_label'), 60, 'Texto da chamada fixa')
    raw_cta = (form.get('cta_link') or '').strip()
    cta_link = public_url(raw_cta)
    if (raw_cta or cta_label) and not (cta_link and cta_label):
        raise ValueError('Preencha o texto e o link http ou https da chamada fixa.')
    return {'name': name, 'cadence': cadence, 'template': template,
            'days': int(form['days']), 'weekday': int(form['weekday']),
            'hour': form['hour'], 'enabled': form.get('enabled') == 'on',
            'prefix': _text(form.get('prefix'), 60, 'Prefixo do assunto'),
            'footer': _text(form.get('footer'), 500, 'Rodapé padrão', multiline=True),
            'opening': _text(form.get('opening'), 800, 'Abertura padrão', multiline=True),
            'cta_link': cta_link, 'cta_label': cta_label}


def seed_edition(report, config=None):
    config = config or {}
    name = config.get('name') or 'HN FastDigest'
    topic = next(iter(report.get('topics', ())), None)
    signal = report.get('signal')
    opening = blank_block()
    opening['heading'] = 'O que importa nesta edição'
    if report.get('posts'):
        opening['body'] = f'{report["posts"]} notícias distintas em {report["editions"]} edições no recorte.'
        if topic:
            opening['body'] += f' {topic["name"]} apareceu em {topic["count"]} notícias.'
    if config.get('opening'):
        opening['body'] = ('\n\n'.join(x for x in (config['opening'], opening['body']) if x))
    reads = []
    for story in report.get('headlines', []):
        link = public_url(story.get('url')) or f'https://news.ycombinator.com/item?id={story["id"]}'
        reads.append({'kind': 'story', 'heading': _line(story.get('title') or 'Leitura', 140),
                      'body': (story.get('summary') or '')[:2400] if not (story.get('summary') or '').startswith('Não foi possível gerar') else '',
                      'label': 'Abrir publicação' if public_url(story.get('url')) else 'Discussão no Hacker News',
                      'link': link})
    evidence = []
    if signal:
        sources = [item['id'] for item in signal.get('sources', []) if type(item.get('id')) is int and item['id'] > 0]
        if sources:
            hypothesis, counterpoint = signal.get('hypothesis'), signal.get('counterpoint')
            body = '\n\n'.join(part for part in (
                f'Hipótese em observação: {hypothesis}' if hypothesis else '',
                f'Contraponto: {counterpoint}' if counterpoint else '',
            ) if part)
            evidence.append({'kind': 'radar', 'heading': _line(signal.get('title') or 'Sinal em observação', 140),
                             'body': body[:2400], 'label': 'Conferir discussão',
                             'link': f'https://news.ycombinator.com/item?id={sources[0]}'})
    blocks = [opening] + (evidence + reads if config.get('template') == 'radar' else reads + evidence)
    if config.get('cta_link'):
        blocks.append({**blank_block('cta'), 'label': config['cta_label'], 'link': config['cta_link']})
    subject_base = config.get('prefix') or name
    subject = f"{subject_base} · {topic['name']}" if topic else subject_base
    preheader = 'Uma seleção de leituras e sinais do Hacker News para revisar nesta edição.' if report.get('posts') else ''
    return validate_edition({'brand': name, 'subject': _line(subject, 120), 'preheader': preheader,
                             'footer': config.get('footer', ''), 'blocks': blocks})


class Studio:
    def __init__(self, path):
        self.path = path

    def initialize(self):
        with closing(sqlite3.connect(self.path, timeout=5)) as conn, conn:
            conn.executescript(SCHEMA)

    @contextmanager
    def connection(self, write=False):
        with closing(sqlite3.connect(self.path, timeout=5)) as conn, conn:
            conn.row_factory = sqlite3.Row
            conn.execute('PRAGMA foreign_keys=ON')
            if write:
                conn.execute('BEGIN IMMEDIATE')
            yield conn

    def series(self, id=None):
        with self.connection() as conn:
            if id is not None:
                return _decode(conn.execute('SELECT * FROM newsletter_series WHERE id=?', (id,)).fetchone(), 'config')
            return [_decode(row, 'config') for row in conn.execute('SELECT * FROM newsletter_series ORDER BY id')]

    def save_series(self, config, *, id=None, revision=None, request_key=None):
        with self.connection(True) as conn:
            if id is not None:
                updated = conn.execute('UPDATE newsletter_series SET config=?,since=?,version=version+1 WHERE id=? AND version=?',
                                       (_encode(config), _now(), id, revision))
                if not updated.rowcount:
                    raise StaleEdit('A série foi atualizada em outra aba. Recarregue a página.')
                return id
            old = conn.execute('SELECT id FROM newsletter_series WHERE request_key=?', (request_key,)).fetchone()
            if old:
                return old['id']
            return conn.execute('INSERT INTO newsletter_series(config,since,request_key) VALUES(?,?,?)',
                                (_encode(config), _now(), request_key)).lastrowid

    def editions(self, limit=30, *, offset=0, series_id=None, state=None):
        with self.connection() as conn:
            return [_decode(row, 'payload') for row in conn.execute('''
                SELECT e.id,e.series_id,e.slot,r.revision,r.state,r.payload,r.created_at
                FROM newsletter_editions e JOIN newsletter_revisions r ON r.edition_id=e.id
                WHERE r.revision=(SELECT MAX(s.revision) FROM newsletter_revisions s WHERE s.edition_id=e.id)
                  AND (? IS NULL OR e.series_id=?)
                  AND (? IS NULL OR r.state=?)
                ORDER BY e.id DESC LIMIT ? OFFSET ?
            ''', (series_id, series_id, state, state, limit, offset))]

    def edition(self, id, revision=None):
        with self.connection() as conn:
            row = conn.execute('''
                SELECT e.id,e.series_id,e.slot,r.revision,r.state,r.payload,r.created_at,r.actor
                FROM newsletter_editions e JOIN newsletter_revisions r ON r.edition_id=e.id
                WHERE e.id=? AND (? IS NULL OR r.revision=?) ORDER BY r.revision DESC LIMIT 1
            ''', (id, revision, revision)).fetchone()
            return _decode(row, 'payload')

    def revisions(self, id):
        with self.connection() as conn:
            return [dict(row) for row in conn.execute('''
                SELECT revision,state,actor,created_at FROM newsletter_revisions
                WHERE edition_id=? ORDER BY revision DESC LIMIT 30
            ''', (id,))]

    def has_slot(self, series_id, slot):
        with self.connection() as conn:
            return conn.execute('SELECT 1 FROM newsletter_editions WHERE series_id=? AND slot=?',
                                (series_id, slot)).fetchone() is not None

    def create(self, payload, actor, *, series_id=None, slot=None, request_key=None, series_revision=None):
        with self.connection(True) as conn:
            if series_revision is not None:
                live = conn.execute('SELECT version FROM newsletter_series WHERE id=?', (series_id,)).fetchone()
                if not live or live['version'] != series_revision:
                    return None, False
            old = conn.execute('''SELECT id FROM newsletter_editions
                                  WHERE (series_id=? AND slot=?) OR request_key=?''',
                               (series_id, slot, request_key)).fetchone()
            if old:
                return old['id'], False
            stamp = _now()
            id = conn.execute('INSERT INTO newsletter_editions(series_id,slot,created_at,request_key) VALUES(?,?,?,?)',
                              (series_id, slot, stamp, request_key)).lastrowid
            conn.execute('INSERT INTO newsletter_revisions VALUES(?,?,?,?,?,?)',
                         (id, 1, stamp, actor, 'draft', _encode(payload)))
            return id, True

    def update(self, id, revision, payload, state, actor):
        with self.connection(True) as conn:
            latest = conn.execute('SELECT MAX(revision) FROM newsletter_revisions WHERE edition_id=?',
                                  (id,)).fetchone()[0]
            if latest != revision:
                raise StaleEdit('Há uma revisão mais recente. Recarregue o editor antes de salvar novamente.')
            conn.execute('INSERT INTO newsletter_revisions VALUES(?,?,?,?,?,?)',
                         (id, revision + 1, _now(), actor, state, _encode(payload)))
        return revision + 1


def next_run(series, now):
    """Next nominal slot in Brasília."""
    config = series['config']
    now = now.astimezone(BRASILIA)
    candidate = datetime.combine(now.date(), time.fromisoformat(config['hour']), BRASILIA)
    if config['cadence'] == 'weekly':
        candidate += timedelta(days=(config['weekday'] - candidate.weekday()) % 7)
    if candidate <= now:
        candidate += timedelta(days=7 if config['cadence'] == 'weekly' else 1)
    return candidate


def due_slot(series, now):
    if not series['config']['enabled']:
        return None
    config = series['config']
    step = 7 if config['cadence'] == 'weekly' else 1
    planned = next_run(series, now) - timedelta(days=step)
    return planned if (planned.date() == now.astimezone(BRASILIA).date()
                       and planned >= datetime.fromisoformat(series['since'])) else None


def text_email(payload):
    parts = [payload['brand'], payload['subject'], payload['preheader']]
    for block in payload['blocks']:
        link = public_url(block['link'])
        parts.extend([block['heading'], block['body'], f"{block['label'] or 'Abrir link'}: {link}" if link else ''])
    parts.append(payload['footer'])
    return '\n\n'.join(part for part in parts if part) + '\n'


def html_email(payload):
    esc = escape
    sections = []
    for block in payload['blocks']:
        heading, body, url = block['heading'], block['body'], public_url(block['link'])
        title = f'<h2 style="margin:0 0 8px;font-size:20px;color:#19251e">{esc(heading)}</h2>' if heading else ''
        paragraphs = ''.join(f'<p style="margin:0 0 12px;color:#35443b;line-height:1.55">{esc(line).replace(chr(10), "<br>")}</p>'
                             for line in body.split('\n\n') if line.strip())
        link = ''
        if url:
            button = 'display:inline-block;background:#27543d;color:#fff;padding:10px 14px;border-radius:5px;text-decoration:none;' if block['kind'] == 'cta' else 'color:#27543d;text-decoration:underline;'
            link = f'<a href="{esc(url)}" style="{button}font-weight:bold">{esc(block["label"] or "Abrir link")}</a>'
        if title or paragraphs or link:
            sections.append(f'<tr><td style="padding:18px 24px;border-bottom:1px solid #e1e7df">{title}{paragraphs}{link}</td></tr>')
    preheader = f'<div style="display:none;max-height:0;overflow:hidden;opacity:0;mso-hide:all">{esc(payload["preheader"])}</div>'
    footer = esc(payload['footer']).replace('\n', '<br>')
    return f'''<!doctype html>
<html lang="pt-BR"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><title>{esc(payload['subject'])}</title></head>
<body style="margin:0;background:#f0f3ef;font-family:Arial,sans-serif">{preheader}
<table role="presentation" width="100%" cellspacing="0" cellpadding="0" border="0" style="background:#f0f3ef">
<tr><td align="center" style="padding:16px 8px">
<!--[if mso]><table role="presentation" width="600"><tr><td><![endif]-->
<table role="presentation" width="100%" cellspacing="0" cellpadding="0" border="0" style="max-width:600px;background:#fff">
<tr><td style="padding:24px;background:#173527;color:#fff"><p style="margin:0 0 8px;font-weight:bold;color:#f8c8a9">{esc(payload['brand'])}</p>
<h1 style="margin:0;font-size:26px;line-height:1.22;color:#fff">{esc(payload['subject'])}</h1></td></tr>
{''.join(sections)}
<tr><td style="padding:18px 24px;color:#46594c;font-size:14px">{footer}</td></tr></table>
<!--[if mso]></td></tr></table><![endif]-->
</td></tr></table></body></html>'''


def mime_email(payload):
    message = EmailMessage()
    message['Subject'] = payload['subject']
    message.set_content(text_email(payload))
    message.add_alternative(html_email(payload), subtype='html')
    return message.as_bytes()
