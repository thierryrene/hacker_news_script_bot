"""Editorial candidates from stored editions; no model calls or publication."""
from collections import Counter
from datetime import datetime, timedelta
import re

from dashboard_analytics import BRASILIA, _utc_midnight

WINDOWS = (7, 14, 30)


def _collect(rows):
    editions = [r for r in rows if r['status'] not in ('draft', 'draft_degraded', 'publishing')]
    posts, labels = {}, {}
    for edition in editions:
        for item in edition['items'] or ():
            post, summary = item['post'], item.get('summary') or {}
            post_id = post.get('id')
            if type(post_id) is not int or post_id <= 0:
                continue
            tags = {}
            for tag in summary.get('tags') or ():
                if isinstance(tag, str) and tag.strip():
                    label = ' '.join(tag.split())
                    key = label.casefold()
                    labels.setdefault(key, label)
                    tags[key] = labels[key]
            posts[post_id] = {**post, 'tags': tags, 'summary': summary.get('tldr'),
                              'edition_id': edition['id']}
    totals = Counter(key for post in posts.values() for key in post['tags'])
    return editions, posts, totals, labels


def build_editorial(store, days, radar, *, today=None):
    if days not in WINDOWS:
        raise ValueError('Período editorial inválido.')
    today = today or datetime.now(BRASILIA).date()
    start = today - timedelta(days=days - 1)
    comparison = start - timedelta(days=days)
    rows, _, _ = store.analytics_snapshot(_utc_midnight(comparison), _utc_midnight(today + timedelta(days=1)))
    boundary = _utc_midnight(start)
    editions, posts, topics, labels = _collect([row for row in rows if row['created_at'] >= boundary])
    old_editions, old_posts, old_topics, _ = _collect([row for row in rows if row['created_at'] < boundary])
    comparable = min(len(editions), len(old_editions)) >= 3 and min(len(posts), len(old_posts)) >= 15
    trends = []
    for key, count in topics.items():
        if count < 2:
            continue
        delta = round(100 * (count / len(posts) - old_topics[key] / len(old_posts))) if comparable else None
        trends.append({'name': labels[key], 'count': count, 'before': old_topics[key], 'delta': delta})
    trends.sort(key=lambda item: (-item['count'], item['name'].casefold()))
    growing = max((t for t in trends if (t['delta'] or 0) > 0),
                  key=lambda item: (item['delta'], item['count']), default=None)
    topics_in_order = ([growing] + [t for t in trends if t != growing] if growing else trends)[:6]

    ranked = sorted(posts.values(), key=lambda p: (-(p.get('score') or 0), p['id']))
    used, seen, headlines = set(), set(), []
    lead_topic = topics_in_order[0]['name'].casefold() if topics_in_order else None
    representative = next((post for post in ranked if lead_topic in post['tags']), None)
    if representative:
        headlines.append(representative)
        seen.add(representative['id'])
        used.update((lead_topic, next(iter(representative['tags']))))
    for post in ranked:
        if post['id'] in seen:
            continue
        primary = next(iter(post['tags']), '')
        if primary and primary not in used:
            headlines.append(post)
            used.add(primary)
            seen.add(post['id'])
        if len(headlines) == 3:
            break
    headlines.extend([p for p in ranked if p['id'] not in seen][:3 - len(headlines)])

    weekly = set(radar.get('weekly', ()))
    signal = next((s for s in radar.get('signals', ()) if s['id'] in weekly and s.get('sources')), None)
    return {'days': days, 'start': start, 'end': today, 'editions': len(editions),
            'posts': len(posts), 'older_editions': len(old_editions), 'older_posts': len(old_posts),
            'topics': topics_in_order, 'comparable': comparable, 'growing': growing,
            'headlines': headlines, 'signal': signal}


def _markdown(value):
    plain = ' '.join(str(value or '').split())
    return re.sub(r'([\\`*_\[\]<>#!|&])', r'\\\1', plain)


def markdown_draft(report):
    start, end = report['start'], report['end']
    lines = [
        '# HN FastDigest — Rascunho editorial',
        f'{start:%d/%m/%Y} a {end:%d/%m/%Y} · horário de Brasília',
        '',
    ]
    if not report['posts']:
        return '\n'.join(lines + ['Ainda não há notícias de edições finalizadas neste período.', ''])
    lines.extend([
        f"{report['posts']} notícias únicas em {report['editions']} edições.",
        '',
    ])
    topic = report['growing'] or next(iter(report['topics']), None)
    if topic:
        lines.extend([
            f"**Pauta sugerida: {_markdown(topic['name'])}.** "
            f"Esse tema apareceu em {topic['count']} de {report['posts']} notícias distintas do período.",
        ])
        if report['growing']:
            lines.append(f"A participação subiu {topic['delta']} pontos percentuais frente à janela anterior.")
        lines.append('')
    lines.extend(('## Leituras para a edição', ''))
    for post in report['headlines']:
        lines.extend([
            f"### {_markdown(post.get('title') or 'Sem título')}",
            _markdown(post.get('summary') or 'Resumo em revisão.'),
            f"[Discussão no Hacker News](https://news.ycombinator.com/item?id={post['id']})",
            '',
        ])
    signal = report['signal']
    if signal:
        lines.extend(['## Sinal em observação', '', f"**{_markdown(signal['title'])}**", '',
                      f"Hipótese: {_markdown(signal.get('hypothesis'))}",
                      f"Contraponto: {_markdown(signal.get('counterpoint'))}",
                      f"Próximo ponto a acompanhar: {_markdown(signal.get('watch'))}", '',
                      'A hipótese vem do Radar semanal e deve ser conferida nas fontes antes da publicação.', ''])
        for source in signal['sources'][:3]:
            source_id = source.get('id')
            if type(source_id) is int and source_id > 0:
                lines.append(f"- [{_markdown(source.get('title'))}](https://news.ycombinator.com/item?id={source_id})")
    return '\n'.join(lines).rstrip() + '\n'
