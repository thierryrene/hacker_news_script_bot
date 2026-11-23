"""Visualizações do relatório, renderizadas sem bibliotecas de gráficos."""

from html import escape

from dashboard_analytics import REPORT_WINDOWS
from dashboard_assets.feedback import emoji

CHANNEL_LABELS = {"telegram": "Telegram", "whatsapp": "WhatsApp"}
DELIVERY_LABELS = {
    "accepted": "Aceitas", "failed": "Falhas", "uncertain": "Incertas", "pending": "Pendentes",
}


def count(value):
    return f"{value:,}".replace(",", ".")


def percent(part, total):
    return f"{part / total:.0%}" if total else "—"


def _metric(label, value, detail):
    return f"""<div class="insight-metric">
<dt>{escape(label)}</dt><dd><strong>{escape(value)}</strong><span>{escape(detail)}</span></dd>
</div>"""


def _empty(text):
    return f'<p class="insight-empty">{escape(text)}</p>'


def _trend(report):
    periods = report["periods"]
    maximum = max(p["articles"] for p in periods)
    if not maximum:
        return _empty("As barras aparecem quando a primeira edição do período for registrada.")
    columns, rows = [], []
    label_every = max(1, (len(periods) - 1 + 5) // 6)
    for i, period in enumerate(periods):
        articles = period["articles"]
        day = period["start"].strftime("%d/%m")
        end = period["end"].strftime("%d/%m")
        interval = day if day == end else f"{day} a {end}"
        visible = day if i % label_every == 0 or i == len(periods) - 1 else ""
        label = f"{interval}: {count(articles)} notícias nas edições"
        columns.append(
            f'<li title="{label}"><div class="trend-bar">'
            f'<progress max="{maximum}" value="{articles}" aria-label="{label}"></progress>'
            f'</div><span class="trend-date" aria-hidden="true">{visible}</span></li>'
        )
        rows.append(f'<tr><th scope="row">{interval}</th><td>{count(period["editions"])}</td>'
                    f'<td>{count(articles)}</td></tr>')
    return (
        f'<div class="trend-area"><div class="trend-scale" aria-hidden="true">'
        f'<span>{count(maximum)}</span><span>0</span></div>'
        f'<ol class="trend-plot" tabindex="0" aria-label="Volume de notícias, escala de 0 a {count(maximum)}">'
        + "".join(columns) + '</ol></div>'
        + '<details class="insight-data"><summary>Ver valores por período</summary>'
          '<div class="table"><table><thead><tr><th scope="col">Período</th><th scope="col">Edições</th>'
          '<th scope="col">Notícias</th></tr></thead><tbody>'
        + "".join(rows) + '</tbody></table></div></details>'
    )


def _topics(topics):
    if not topics:
        return _empty("Ainda não há notícias com temas no período.")
    maximum = topics[0][1]
    bars = []
    for topic, value in topics:
        safe_topic = escape(topic)
        bars.append(f"""<li><div><span>{safe_topic}</span><strong>{count(value)}</strong></div>
<progress max="{maximum}" value="{value}" aria-label="{safe_topic}: {count(value)} notícias"></progress></li>""")
    return f'<ol class="topic-bars">{"".join(bars)}</ol>'


def _channels(channels):
    rows = []
    for channel, label in CHANNEL_LABELS.items():
        states = channels[channel]
        total = sum(states.values())
        if total:
            accepted = states["accepted"]
            figures = "".join(
                f'<span><strong>{count(states[state])}</strong> {caption.lower()}</span>'
                for state, caption in DELIVERY_LABELS.items()
            )
            body = (
                f'<progress max="{total}" value="{accepted}" aria-label="{label}: {count(accepted)} de {count(total)} partes aceitas"></progress>'
                f'<div class="delivery-figures">{figures}</div>'
            )
        else:
            body = '<p class="muted">Sem partes registradas no período.</p>'
        rows.append(f'<li><div class="report-row"><strong>{label}</strong><span>{percent(states["accepted"], total)}</span></div>{body}</li>')
    return f'<ul class="delivery-bars">{"".join(rows)}</ul>'


def _ranked_articles(articles):
    if not articles:
        return _empty("O ranking aparece quando houver notícias nas edições.")
    rows = []
    for post in articles:
        rows.append(f"""<li><a href="https://news.ycombinator.com/item?id={post['id']}" rel="noopener noreferrer">{escape(post['title'])}</a>
<strong>{count(post['score'])} pts</strong><small>{count(post['comments'])} comentários</small></li>""")
    return f'<ol class="ranked-articles">{"".join(rows)}</ol>'


def analytics_view(report):
    if report is None:
        return ""
    days = report["days"]
    choices = "".join(
        f'<a href="/?dias={option}" aria-current="true">{option} dias</a>'
        if days == option else f'<a href="/?dias={option}">{option} dias</a>'
        for option in REPORT_WINDOWS
    )
    totals = report["channels"].values()
    accepted = sum(channel["accepted"] for channel in totals)
    parts = sum(sum(channel.values()) for channel in totals)
    hits, checks = report["cache_hits"], report["cache_checks"]
    entries = report["article_entries"]
    repeats = entries - report["unique_articles"]
    kpis = "".join((
        _metric("Notícias únicas", count(report["unique_articles"]),
                f'{count(report["article_entries"])} aparições nas edições'),
        _metric("Edições registradas", count(report["editions"]),
                f'{count(report["previews"])} ainda em prévia'),
        _metric("Partes aceitas", percent(accepted, parts),
                f"{count(accepted)} de {count(parts)} registradas" if parts else "Sem entregas registradas"),
        _metric("Repetição de notícias", percent(repeats, entries),
                f"{count(repeats)} de {count(entries)} aparições repetem uma notícia no período"),
        _metric("Uso do cache", percent(hits, checks),
                f"{count(hits)} de {count(checks)} consultas" if checks else "Sem consultas registradas"),
    ))
    duration = report["median_duration"]
    med = f'{duration:.1f}'.replace(".", ",") + " s" if duration is not None else "—"
    cadence = "por grupo de até sete dias" if days == 90 else "por dia"
    return f"""<section class="insights" aria-labelledby="insights-title">
<div class="report-heading">
<div><h2 id="insights-title">{emoji("📊")}Indicadores</h2><p class="muted">{report['start']:%d/%m/%Y} a {report['end']:%d/%m/%Y} · horário de Brasília</p></div>
<div class="report-period" role="group" aria-label="Período dos indicadores">{choices}</div>
</div>
<dl class="insight-metrics">{kpis}</dl>
<div class="report-grid content-report">
<figure class="card report-card"><figcaption><h3>Volume de notícias</h3>
<p>Notícias que apareceram nas edições, {cadence}.</p></figcaption>{_trend(report)}</figure>
<figure class="card report-card"><figcaption><h3>Temas mais frequentes</h3>
<p>Notícias únicas por tema. Uma notícia pode ter vários temas.</p></figcaption>{_topics(report["top_topics"])}</figure>
</div>
<div class="report-grid">
<figure class="card report-card"><figcaption><h3>Entregas por canal</h3>
<p>Partes aceitas pela API entre as registradas para as edições do período.</p></figcaption>{_channels(report["channels"])}</figure>
<section class="card report-card"><h3>Destaques por pontuação</h3>
<p class="report-caption">Pontuação e comentários da última aparição de cada notícia no período.</p>{_ranked_articles(report["top_articles"])}</section>
</div>
<p class="report-footnote"><strong>Operação no período</strong> · {count(report['runs'])} execuções · duração mediana {med}</p>
</section>"""
