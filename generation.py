"""Geração de uma edição editorial, independente de publicação."""

import json
import re
import time
import unicodedata
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import parse_qsl

import cache
import editorial_config
import hn_summary as hn
from hn_summary import SourceUnavailable as SourceUnavailable
from llm import LLMConfigurationError
from safe_fetch import public_url_parts

POST_FALLBACK = {'emoji': '📰', 'tldr': 'Não foi possível gerar um resumo detalhado.', 'tags': []}
COMMENT_FALLBACK = {'summary': '', 'tone': 'neutro'}
AUTH_PARAMETER = re.compile(
    r'token|password|credential|signature|api[_-]?key|^(key|auth|code|sig|x-amz-.+|x-goog-.+)$', re.I,
)


def _public_link(url):
    try:
        parts, _, _ = public_url_parts(url)
        if any(AUTH_PARAMETER.search(key) for key, _ in parse_qsl(parts.query + '&' + parts.fragment)):
            return None
        return url
    except ValueError:
        return None


def _nonempty(value, limit):
    return isinstance(value, str) and 0 < len(value.strip()) <= limit and not re.search(r'<[^>]+>', value)


def _single_emoji(value):
    if not _nonempty(value, 12):
        return False
    value = value.strip()
    if re.fullmatch(r'[#*0-9]\ufe0f?\u20e3|[\U0001f1e6-\U0001f1ff]{2}', value):
        return True
    for component in value.split('\u200d'):
        if not component or unicodedata.category(component[0]) != 'So':
            return False
        if any(c not in '\ufe0f' and not (
            '\U0001f3fb' <= c <= '\U0001f3ff' or '\U000e0020' <= c <= '\U000e007f'
        ) for c in component[1:]):
            return False
    return True


def _post_summary(row):
    emoji, tldr, tags = row.get('emoji'), row.get('tldr'), row.get('tags')
    if not _single_emoji(emoji):
        return None
    if not _nonempty(tldr, 1200) or tldr.strip() == POST_FALLBACK['tldr']:
        return None
    if not isinstance(tags, list) or not 1 <= len(tags) <= 3 or not all(_nonempty(tag, 40) for tag in tags):
        return None
    return {'emoji': emoji.strip(), 'tldr': tldr.strip(), 'tags': [tag.strip() for tag in tags]}


def _comment_summary(row):
    summary, tone = row.get('summary'), row.get('tone')
    if _nonempty(summary, 1200) and isinstance(tone, str) and tone in hn.TONE_EMOJI:
        return {'summary': summary.strip(), 'tone': tone}
    return None


def _predict(call, warnings, warning):
    try:
        return call()
    except LLMConfigurationError:
        raise
    except Exception:
        warnings.append(warning)
        return None


def _validated_rows(response, posts, validate, warnings, warning):
    expected_ids = {post['id'] for post in posts}
    rows = response.get('items') if isinstance(response, dict) else None
    if not isinstance(rows, list):
        if warning not in warnings:
            warnings.append(warning)
        return {}
    accepted = {}
    seen = set()
    invalid = False
    for row in rows:
        post_id = row.get('id') if isinstance(row, dict) else None
        if type(post_id) is not int or post_id not in expected_ids:
            invalid = True
            continue
        if post_id in seen:
            accepted.pop(post_id, None)
            invalid = True
            continue
        seen.add(post_id)
        summary = validate(row)
        if summary is not None:
            accepted[post_id] = summary
    if invalid or set(accepted) != expected_ids:
        warnings.append(warning)
    return accepted


def _scrape(post):
    url = post['url']
    if url and hn.extract_domain(url) != 'discussão hn':
        post['fetchedText'], post['fetchedWords'] = hn.fetch_link_content(url)


def _load_comments(post, editorial):
    try:
        if editorial['comment_limit'] == 5 and editorial['comment_chars'] == 400:
            return hn.fetch_top_comments(post.get('kids'))
        return hn.fetch_top_comments(post.get('kids'), limit=editorial['comment_limit'], chars=editorial['comment_chars'])
    except SourceUnavailable:
        return None


def _editorial_post(post):
    clean = {
        'id': post['id'],
        'title': post['title'].strip()[:500],
        'score': post['score'],
        'url': _public_link(post.get('url')),
    }
    for key in ('descendants', 'time', 'fetchedWords'):
        value = post.get(key)
        if type(value) is int and 0 <= value <= 9_999_999_999:
            clean[key] = value
    return clean


def generate(config, previous_ids, use_cache=True):
    """Retorna a edição serializável e as métricas da geração."""
    started = stage_started = time.monotonic()
    warnings = []
    timings = {}
    counts = {'post_hits': 0, 'post_misses': 0, 'comment_hits': 0, 'comment_misses': 0}
    provider = {'provider': config['llm_provider'], 'model': config['llm_model']}

    editorial = {**editorial_config.host_defaults(), **config}
    ttl = editorial['cache_ttl_days']
    signature = cache.get_hash(json.dumps([provider, editorial['prompt_comment'],
                                          editorial['comment_limit'], editorial['comment_chars']]))
    def instructions(name):
        value = editorial[name]
        return {} if value == editorial_config.DEFAULTS[name] else {'instructions': value}

    def mark(stage):
        nonlocal stage_started
        now = time.monotonic()
        timings[stage] = round((now - stage_started) * 1000)
        stage_started = now

    def result(content):
        return content, {
            'cache': counts,
            'duration_ms': round((time.monotonic() - started) * 1000),
            'timings_ms': timings,
            'degraded': bool(warnings),
            'warnings': warnings,
        }

    raw_posts = hn.get_hacker_news_top(config['min_score'], config['max_posts'], diagnostics=warnings)
    mark('source')
    previous_ids = set(previous_ids)
    post_ids = [post['id'] for post in raw_posts]
    content = {'intro': '', 'novelty': hn.compute_novelty(post_ids, previous_ids), 'items': [], 'post_ids': post_ids,
               'presentation': {name: editorial[name] for name in editorial_config.PRESENTATION}}
    if not raw_posts:
        return result(content)

    posts = []
    for raw in raw_posts:
        post = _editorial_post(raw)
        post['kids'] = raw.get('kids')
        post['text'] = raw['text'][:editorial['excerpt_chars']] if isinstance(raw.get('text'), str) else ''
        posts.append(post)
    if use_cache:
        cache.init_db()

    comments = {}
    missing_comments = []
    for post in posts:
        post_id = post['id']
        if not editorial['comment_limit']:
            continue
        cached = cache.get_comment_summary(post_id, post.get('descendants'), ttl=ttl, signature=signature,
                                           growth_threshold=editorial['comment_refresh_growth']) if use_cache else None
        comment = _comment_summary(cached) if isinstance(cached, dict) else None
        if comment:
            comments[post_id] = comment
            counts['comment_hits'] += 1
        elif post['kids']:
            missing_comments.append(post)
            counts['comment_misses'] += 1

    with ThreadPoolExecutor(max_workers=10) as executor:
        scraped = executor.map(_scrape, posts)
        raw_comments = executor.map(lambda post: _load_comments(post, editorial), missing_comments)
        list(scraped)
        loaded_comments = list(raw_comments)
    mark('downloads')

    comment_batch = []
    for post, raw_comment in zip(missing_comments, loaded_comments):
        if raw_comment:
            post['rawComments'] = raw_comment
            comment_batch.append(post)
        elif raw_comment is None and 'hn_comments_unavailable' not in warnings:
            warnings.append('hn_comments_unavailable')

    summaries = {}
    missing_posts = []
    for post in posts:
        post_id = post['id']
        if post.get('fetchedText'):
            post['fetchedText'] = post['fetchedText'][:editorial['excerpt_chars']]
        hashed = cache.get_hash(json.dumps([provider, editorial['prompt_post'], post['title'],
                                           post.get('fetchedText') or post['text']]))
        post['text_hash'] = hashed
        try:
            cached = cache.get_post_summary(post_id, hashed, ttl=ttl) if use_cache else None
        except ValueError:
            cached = None
        summary = _post_summary(cached) if isinstance(cached, dict) else None
        if summary:
            summaries[post_id] = summary
            counts['post_hits'] += 1
        else:
            missing_posts.append(post)
            counts['post_misses'] += 1

    if missing_posts:
        warning = 'post_summaries_incomplete'
        attempt_warnings = []
        response = _predict(lambda: hn.summarize_posts(missing_posts, **provider, **instructions('prompt_post')), attempt_warnings, warning)
        summaries.update(_validated_rows(response, missing_posts, _post_summary, attempt_warnings, warning))
        retry_posts = [post for post in missing_posts if post['id'] not in summaries]
        if retry_posts:
            attempt_warnings.clear()
            response = _predict(lambda: hn.summarize_posts(retry_posts, **provider, **instructions('prompt_post')), attempt_warnings, warning)
            summaries.update(_validated_rows(response, retry_posts, _post_summary, attempt_warnings, warning))
        if attempt_warnings:
            warnings.append(warning)
    if comment_batch:
        warning = 'comment_summaries_incomplete'
        response = _predict(lambda: hn.summarize_comments(comment_batch, **provider, **instructions('prompt_comment')), warnings, warning)
        comments.update(_validated_rows(response, comment_batch, _comment_summary, warnings, warning))
    mark('summaries')

    final_summaries = [summaries.get(post_id, dict(POST_FALLBACK, tags=[])) for post_id in post_ids]
    response = _predict(lambda: hn.summarize_daily_intro(posts, final_summaries, **provider, **instructions('prompt_intro')),
                        warnings, 'intro_unavailable') if editorial['show_intro'] else None
    headline = response.get('headline') if isinstance(response, dict) else None
    if _nonempty(headline, 600):
        content['intro'] = headline.strip()
    elif editorial['show_intro'] and 'intro_unavailable' not in warnings:
        warnings.append('intro_unavailable')
    mark('intro')

    if use_cache:
        for post in missing_posts:
            post_id = post['id']
            if post_id in summaries:
                cache.save_post_summary(post_id, post['title'], post['url'], post['text_hash'], summaries[post_id])
        for post in comment_batch:
            post_id = post['id']
            if post_id in comments:
                comment = comments[post_id]
                cache.save_comment_summary(post_id, comment['summary'], post.get('descendants'), comment['tone'], signature=signature)
    mark('cache_write')

    content['items'] = [
        {'post': _editorial_post(post), 'rank': rank, 'summary': summary,
         'comment': comments.get(post['id'], dict(COMMENT_FALLBACK)), 'is_new': post['id'] not in previous_ids}
        for rank, (post, summary) in enumerate(zip(posts, final_summaries), 1)
    ]
    return result(content)
