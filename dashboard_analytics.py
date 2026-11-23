"""Métricas de leitura do histórico operacional, agrupadas no fuso de Brasília."""

from collections import Counter, defaultdict
from datetime import datetime, time, timedelta, timezone
from statistics import median
from zoneinfo import ZoneInfo

BRASILIA = ZoneInfo("America/Sao_Paulo")
REPORT_WINDOWS = (7, 30, 90)
CHANNELS = ("telegram", "whatsapp")
DELIVERY_STATES = {
    "accepted": "accepted", "failed": "failed", "uncertain": "uncertain",
    "pending": "pending", "sending": "pending",
}


def _number(value):
    return value if type(value) is int and value >= 0 else 0


def _utc_midnight(day):
    return datetime.combine(day, time.min, BRASILIA).astimezone(timezone.utc).isoformat()


def build_report(store, days, *, today=None):
    if days not in REPORT_WINDOWS:
        raise ValueError("Janela de indicadores inválida.")
    today = today or datetime.now(BRASILIA).date()
    first_day = today - timedelta(days=days - 1)
    editions, deliveries, runs = store.analytics_snapshot(
        _utc_midnight(first_day), _utc_midnight(today + timedelta(days=1)),
    )
    # Preserve dias com zero e use grupos de até sete dias no período mais longo.
    step = 7 if days == 90 else 1
    periods = [
        {"start": first_day + timedelta(days=i),
         "end": min(first_day + timedelta(days=i + step - 1), today),
         "articles": 0, "editions": 0}
        for i in range(0, days, step)
    ]
    period_posts = [set() for _ in periods]
    period_topics = [defaultdict(set) for _ in periods]
    latest_posts = {}
    topics = defaultdict(set)
    topic_labels = {}
    previews = 0
    for edition in editions:
        day = datetime.fromisoformat(edition["created_at"]).astimezone(BRASILIA).date()
        bucket = (day - first_day).days // step
        period = periods[bucket]
        period["editions"] += 1
        previews += edition["status"] in ("draft", "draft_degraded")
        for item in edition["items"] or ():
            post = item.get("post") or {}
            post_id = _number(post.get("id"))
            if not post_id:
                continue
            period["articles"] += 1
            period_posts[bucket].add(post_id)
            # As edições vêm em ordem cronológica. Use a pontuação mais recente.
            latest_posts[post_id] = {
                "id": post_id, "title": post.get("title") or "Sem título",
                "score": _number(post.get("score")), "comments": _number(post.get("descendants")),
            }
            for topic in (item.get("summary") or {}).get("tags") or ():
                if not isinstance(topic, str):
                    continue
                label = topic.strip()
                if label:
                    key = label.casefold()
                    topics[key].add(post_id)
                    period_topics[bucket][key].add(post_id)
                    topic_labels.setdefault(key, label)

    channel_totals = {channel: Counter() for channel in CHANNELS}
    for delivery in deliveries:
        state = DELIVERY_STATES.get(delivery["status"])
        if state and delivery["channel"] in channel_totals:
            channel_totals[delivery["channel"]][state] += delivery["parts"]

    cache_hits = cache_checks = 0
    durations = []
    for run in runs:
        cache = run["cache"] or {}
        hits = _number(cache.get("post_hits")) + _number(cache.get("comment_hits"))
        cache_hits += hits
        cache_checks += hits + _number(cache.get("post_misses")) + _number(cache.get("comment_misses"))
        elapsed = run["duration_seconds"]
        if run["status"] != "running" and elapsed is not None and elapsed >= 0:
            durations.append(elapsed)

    ranked_topics = sorted(topics, key=lambda k: (-len(topics[k]), k))
    return {
        "topic_trends": [(topic_labels[key], [round(100 * len(bucket[key]) / len(posts), 1) if posts else None
                         for bucket, posts in zip(period_topics, period_posts)]) for key in ranked_topics[:3]],
        "discussed": sorted((p for p in latest_posts.values() if p["comments"]),
                            key=lambda p: (-p["comments"], -p["score"], p["id"]))[:12],
        "days": days, "start": first_day, "end": today, "periods": periods,
        "editions": len(editions), "previews": previews, "unique_articles": len(latest_posts),
        "article_entries": sum(period["articles"] for period in periods),
        "top_topics": [
            (topic_labels[key], len(topics[key]))
            for key in ranked_topics[:6]
        ],
        "top_articles": sorted(latest_posts.values(), key=lambda p: (-p["score"], p["id"]))[:5],
        "channels": channel_totals, "runs": len(runs),
        "cache_hits": cache_hits, "cache_checks": cache_checks,
        "median_duration": median(durations) if durations else None,
    }
