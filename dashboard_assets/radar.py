"""Read-only market radar templates."""

from datetime import datetime
from html import escape
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

RADAR_PERIODS = (7, 30, 90)
ZONE = ZoneInfo("America/Sao_Paulo")
STATUSES = {
    "emerging": "Emergente", "watching": "Em acompanhamento",
    "confirmed": "Confirmado", "weakened": "Enfraquecido",
}
GROUPS = (
    ("Emergentes", ("emerging",), "Nenhum sinal emergente neste recorte."),
    ("Em acompanhamento", ("watching",), "Nenhum sinal em acompanhamento neste recorte."),
    ("Confirmados ou enfraquecidos", ("confirmed", "weakened"),
     "Nenhuma hipótese foi confirmada ou enfraquecida neste recorte."),
)
SOURCE_KINDS = {
    "primary": "Fonte primária", "independent": "Fonte independente",
    "community": "Relato da comunidade", "repercussion": "Repercussão",
    "unknown": "Origem a verificar",
}
COVERAGE_STATUSES = {
    "ok": "Completa", "complete": "Completa", "partial": "Parcial",
    "failed": "Falhou", "missing": "Sem observação", "skipped": "Não executada",
}


def _text(value):
    return escape("" if value is None else str(value), quote=True)


def _when(stamp):
    try:
        if isinstance(stamp, (int, float)):
            value = datetime.fromtimestamp(stamp, ZONE)
        else:
            value = datetime.fromisoformat(stamp)
            if value.tzinfo is None:
                value = value.replace(tzinfo=ZONE)
        return value.astimezone(ZONE).strftime("%d/%m %H:%M")
    except (TypeError, ValueError, OverflowError, OSError):
        return "—"


def _url(value):
    try:
        if not isinstance(value, str) or "\\" in value or any(c.isspace() or ord(c) < 32 for c in value):
            return ""
        parsed = urlsplit(value)
        if parsed.scheme in ("http", "https") and parsed.hostname and parsed.username is None:
            return _text(value)
    except ValueError:
        pass
    return ""


def _traction(value):
    if isinstance(value, (int, float)) and not isinstance(value, bool) and 0 <= value <= 100:
        return f'<meter min="0" max="100" value="{int(value)}">{int(value)}/100</meter><span>{int(value)}/100</span>'
    return '<span class="muted">Sem amostra comparável</span>'


def _sources(sources, index):
    rows = []
    for source in sources:
        title = _text(source.get("title") or "Fonte")
        url = _url(source.get("url"))
        hn_id = str(source.get("id", ""))
        if not url and hn_id.isascii() and hn_id.isdecimal():
            url = f"https://news.ycombinator.com/item?id={hn_id}"
        item = f'<a href="{url}" rel="noopener noreferrer">{title}</a>' if url else title
        kind = source.get("kind")
        label = SOURCE_KINDS.get(kind, kind or "Origem a verificar")
        identifier = f' id="radar-fonte-{index}-{hn_id}"' if hn_id.isascii() and hn_id.isdecimal() else ""
        rows.append(f'<li{identifier}>{item}<div class="muted">{_text(label)} · {_when(source.get("published_at"))}</div></li>')
    return f'<ul class="radar-sources">{"".join(rows)}</ul>' if rows else '<p class="muted">Sem fontes registradas.</p>'


def _timeline(timeline):
    if not timeline:
        return '<p class="muted">A série começa quando houver observações comparáveis.</p>'
    rows = "".join(f'<li><time>{_when(item.get("at"))}</time><div>{_traction(item.get("traction"))}</div></li>'
                   for item in timeline)
    return f'<ul class="radar-timeline">{rows}</ul>'


def _reference_links(references, index):
    items = [
        f'<li><a href="#radar-fonte-{index}-{ref}">Fonte {ref}</a></li>'
        for ref in references if str(ref).isascii() and str(ref).isdecimal()
    ]
    return f'<ul class="radar-references">{"".join(items)}</ul>' if items else ""


def _details(signal, index):
    references = signal.get("references") or {"fact": signal.get("fact_source_ids") or []}
    source_ids = {str(s.get("id")) for s in signal.get("sources") or []}
    fields = (
        ("fact", "Fato observado", "Fato ainda em revisão."),
        ("affected", "Quem pode ser afetado", "Ainda em avaliação."),
        ("hypothesis", "Hipótese", "Sem hipótese sustentada neste recorte."),
        ("counterpoint", "Contraponto", "Ainda faltam evidências para formular um contraponto."),
        ("watch", "Próximo indicador", "Aguardando novas observações."),
    )
    details = "".join(
        f"<dt>{label}</dt><dd>{_text(signal.get(key) or fallback)}"
        + _reference_links((ref for ref in references.get(key, []) if str(ref) in source_ids), index)
        + "</dd>"
        for key, label, fallback in fields
    )
    return f'<dl class="radar-notes">{details}</dl>'


def _factors(signal):
    factors = signal.get("traction_factors") or {}
    if not factors:
        return ""
    observations = []
    for key, label in (
        ("growth_points_per_hour", "pontos/h"),
        ("growth_comments_per_hour", "comentários/h"),
        ("hours_observed", "horas de observação"),
        ("similar_age_sample", "posts de idade semelhante"),
    ):
        number = factors.get(key)
        if isinstance(number, (int, float)) and not isinstance(number, bool):
            observations.append(f"{number:g} {label}")
    return f'<p class="muted">{" · ".join(observations)}</p>' if observations else ""


def _signal(signal, index):
    theme = _text(signal.get("theme") or "Sem tema")
    title = _text(signal.get("title") or "Sinal em revisão")
    status = _text(STATUSES.get(signal.get("status"), "Em acompanhamento"))
    evidence = _text(signal.get("evidence") or "Em avaliação")
    review = signal.get("review") or {}
    reason = review.get("reason") or signal.get("status_reason")
    reason_html = ""
    if reason:
        timestamp = f' ({_when(review["at"])})' if review.get("at") is not None else ""
        reason_html = (f'<p class="muted">{_text(reason)}{timestamp}</p>'
                       + _reference_links(review.get("source_ids", []), index))
    open_sources = " open" if signal.get("sources") else ""
    return f"""<article id="radar-sinal-{index}" class="card radar-signal">
<header><div class="radar-tags"><span class="tag">{theme}</span><span class="tag">{status}</span></div>
<h3>{title}</h3>{reason_html}</header>
<div class="radar-scores"><div><strong>Tração</strong><div>{_traction(signal.get("traction"))}</div></div>
<div><strong>Evidência</strong><span>{evidence}</span></div></div>
{_factors(signal)}
{_details(signal, index)}
<details{open_sources}><summary>Fontes ({len(signal.get("sources") or [])})</summary>{_sources(signal.get("sources") or [], index)}</details>
<details><summary>Linha do tempo</summary>{_timeline(signal.get("timeline") or [])}</details></article>"""


def _coverage(data):
    if not data:
        return '<p class="muted">Sem coletas registradas neste período.</p>'
    if isinstance(data, str):
        return f'<p class="muted">{_text(data)}</p>'
    if isinstance(data, dict):
        if data.get("checks") == 0:
            return '<p class="muted">Sem coletas registradas neste período.</p>'
        labels = {"successful": "completas", "complete": "completas", "ok": "completas",
                  "partial": "parciais", "failed": "com falha", "missing": "sem observação"}
        statuses = [f'{_text(value)} {_text(labels[key])}' for key, value in data.items() if key in labels]
        if statuses:
            interval = ""
            if data.get("first_at") is not None and data.get("last_at") is not None:
                interval = f'<p class="muted">Primeira coleta: {_when(data["first_at"])} · Última: {_when(data["last_at"])}</p>'
            return f'<p class="muted">Coletas: {" · ".join(statuses)}.</p>{interval}'
        return '<p class="muted">Cobertura registrada para o período.</p>'
    records = [row for row in data if isinstance(row, dict)]
    if not records:
        return '<p class="muted">Sem coletas registradas neste período.</p>'
    labels = {"newstories": "Notícias novas", "showstories": "Show HN", "revisit": "Revisitas"}
    rows = []
    for row in records[:40]:
        feed = row.get("feed")
        status = row.get("status")
        rows.append(f'<li>{_when(row.get("at") or row.get("observed_at") or row.get("bucket"))}'
                    f' · {_text(labels.get(feed, feed or "Coleta"))}'
                    f' · {_text(COVERAGE_STATUSES.get(status, status or "Registrada"))}</li>')
    return f'<details><summary>Cobertura recente ({len(records)} registros)</summary><ul>{"".join(rows)}</ul></details>'


def radar_view(report, days, theme):
    signals = report.get("signals") or []
    available = report.get("themes") or [item.get("theme") for item in signals]
    themes = sorted({item for item in [*available, theme] if isinstance(item, str) and item})
    periods = "".join(f'<option value="{day}"{" selected" if days == day else ""}>{day} dias</option>'
                      for day in RADAR_PERIODS)
    theme_options = "".join(f'<option value="{_text(item)}"{" selected" if theme == item else ""}>{_text(item)}</option>'
                            for item in themes)
    by_id = {str(signal.get("id")): (index, signal) for index, signal in enumerate(signals, 1)}
    weekly = []
    for ref in (report.get("weekly") or [])[:5]:
        key = str(ref.get("id")) if isinstance(ref, dict) else str(ref)
        if key in by_id:
            index, signal = by_id[key]
            weekly.append(f'<li><a href="#radar-sinal-{index}">{_text(signal.get("title") or "Sinal em revisão")}</a></li>')
    highlights = f'<ol>{"".join(weekly)}</ol>' if weekly else '<p class="muted">Nenhum sinal selecionado no recorte exibido.</p>'
    groups = []
    for label, states, empty in GROUPS:
        selected = "".join(_signal(signal, index) for index, signal in enumerate(signals, 1)
                           if signal.get("status") in states)
        body = '<div class="radar-cards">' + selected + '</div>' if selected else f'<p class="card muted">{empty}</p>'
        groups.append(f'<section class="radar-group"><h2>{label}</h2>{body}</section>')
    return f"""<div class="radar-page">
<p class="muted">Acompanhe hipóteses de mercado sugeridas por discussões do Hacker News. Tração mede atenção; evidência indica quanto as fontes sustentam a hipótese.</p>
<form class="card radar-filters" method="get" action="/radar">
<label>Período<select name="dias">{periods}</select></label>
<label>Tema<select name="tema"><option value="">Todos os temas</option>{theme_options}</select></label>
<button type="submit">Aplicar filtros</button></form>
<div class="card radar-summary"><div><h2>Síntese semanal</h2>{highlights}</div>
<div><h2>Cobertura</h2><p class="muted">Última análise (Brasília): {_when(report.get("generated_at"))}</p>
{_coverage(report.get("coverage"))}</div></div>
{"".join(groups)}
</div>"""
