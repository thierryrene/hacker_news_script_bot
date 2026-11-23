"""Renderização HTML do painel. Todo valor dinâmico é escapado."""

import re
import secrets
from datetime import datetime
from html import escape
from urllib.parse import quote, urlsplit
from zoneinfo import ZoneInfo

from dashboard_assets.analytics import analytics_view

CHANNELS = {"telegram": "Telegram", "whatsapp": "WhatsApp"}
STATUS = {
    "accepted": "Aceito", "completed": "Concluído", "degraded": "Degradado",
    "disabled": "Desativado", "draft": "Prévia", "draft_degraded": "Prévia degradada",
    "empty": "Sem notícias elegíveis", "failed": "Falha", "generated": "Gerada",
    "interrupted": "Interrompido", "not_run": "Sem envio", "partial": "Parcial",
    "pending": "Pendente", "published": "Publicada", "publishing": "Publicando", "queued": "Na fila",
    "running": "Em andamento", "sending": "Enviando", "succeeded": "Concluído", "unavailable": "Fonte indisponível",
    "uncertain": "Entrega incerta", "unconfigured": "Sem credencial", "skipped": "Ignorado",
}
ACTIONS = {"preview": "Gerar prévia", "publish": "Publicar edição",
           "retry": "Repetir entrega", "settings": "Salvar configuração"}
DRAFT_STATUSES = ("draft", "draft_degraded")
ORIGINS = {"cli": "Linha de comando", "timer": "Agendamento", "dashboard": "Painel",
           "worker": "Fila do painel", "bot": "Bot", "scheduled": "Agendamento",
           "preview": "Prévia", "manual": "Execução manual"}
BRASILIA = ZoneInfo("America/Sao_Paulo")


class HttpError(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


def e(value):
    return escape(str(value) if value is not None else "", quote=True)


def when(value):
    try:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        if dt.tzinfo is None:
            return "—"
        return dt.astimezone(BRASILIA).strftime("%d/%m/%Y %H:%M")
    except (ValueError, OverflowError):
        return "—"


def duration(run):
    stats = run.get("stats") or {}
    milliseconds = stats.get("total_duration_ms", stats.get("duration_ms"))
    if isinstance(milliseconds, (int, float)) and 0 <= milliseconds < 1e12:
        return f"{milliseconds / 1000:.1f} s"
    try:
        start = datetime.fromisoformat(run["started_at"].replace("Z", "+00:00"))
        end = datetime.fromisoformat(run["finished_at"].replace("Z", "+00:00"))
        return f"{(end - start).total_seconds():.1f} s"
    except (AttributeError, KeyError, TypeError, ValueError, OverflowError):
        return "—"


def badge(status):
    style = {
        "accepted": "good", "completed": "good", "published": "good", "succeeded": "good",
        "degraded": "warn", "draft_degraded": "warn", "partial": "warn",
        "uncertain": "warn", "failed": "bad", "unavailable": "bad",
    }.get(status, "neutral")
    return f'<span class="status {style}">{e(STATUS.get(status, "Sem estado"))}</span>'


def number(value):
    return e(value) if type(value) is int else "—"


def edition_href(edition):
    return "/edicao/" + quote(str(edition.get("id", "")), safe="")


def action_form(action, token, label, **fields):
    inputs = {"csrf": token, "request_id": secrets.token_hex(16), **fields}
    hidden = "".join(f'<input type="hidden" name="{e(key)}" value="{e(value)}">'
                     for key, value in inputs.items())
    return f'<form method="post" action="/acao/{action}">{hidden}<button>{e(label)}</button></form>'


def page(title, content, path, allow_actions, allow_settings=False, *, radar_enabled=False):
    links = (("/", "Visão geral"), ("/historico", "Histórico"), ("/semanal", "Semanal"),
             ("/configuracao", "Configuração"), ("/jobs", "Fila"))
    if radar_enabled:
        links = (*links, ("/radar", "Radar"))
    links = (*links, ("/newsletter", "Newsletter"))
    nav = "".join(f'<a href="{href}"{" aria-current=page" if href == path else ""}>{label}</a>'
                  for href, label in links)
    mode = "Ações habilitadas" if allow_actions else "Configuração editável" if allow_settings else "Modo leitura"
    return f"""<!doctype html>
<html lang="pt-BR"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>{e(title)} · HN FastDigest</title><link rel="stylesheet" href="/painel.css"></head>
<body><a class="skip" href="#main">Ir para o conteúdo</a>
<header class="masthead border-b-orange-200! shadow-sm!"><div class="wrap bar max-w-6xl! gap-y-3!">
<a href="/" class="brand text-lg! tracking-tight!"><span aria-hidden="true">HN</span> FastDigest</a>
<nav aria-label="Navegação principal">{nav}</nav><small class="mode rounded-full bg-slate-100 px-3 py-1 font-medium text-slate-700!">{mode}</small>
</div></header>
<main class="wrap max-w-6xl!" id="main"><h1 class="text-slate-950 tracking-tight! font-bold!">{e(title)}</h1>{content}</main>
</body></html>"""


def _run_summary(run):
    if not run:
        return '<p class="muted">Nenhuma execução registrada.</p>'
    stats = run.get("stats") or {}
    counts = (
        ("Notícias elegíveis", ("eligible", "eligible_count")),
        ("Notícias na edição", ("posts", "post_count", "selected", "selected_count")),
        ("Erros de download", ("download_errors", "fetch_errors")),
    )
    metrics = []
    for label, keys in counts:
        value = next((stats[key] for key in keys if type(stats.get(key)) is int), None)
        if value is not None:
            metrics.append(f"<dt>{label}</dt><dd>{number(value)}</dd>")
    cache = stats.get("cache") or {}
    for label, key in (("Resumos em cache", "post_hits"), ("Comentários em cache", "comment_hits")):
        if type(cache.get(key)) is int:
            metrics.append(f"<dt>{label}</dt><dd>{number(cache[key])}</dd>")
    return f"""<p>{badge(run.get("status"))}</p><dl class="facts">
<dt>Origem</dt><dd>{e(ORIGINS.get(run.get("origin"), "—"))}</dd>
<dt>Início</dt><dd>{when(run.get("started_at"))}</dd>
<dt>Fim</dt><dd>{when(run.get("finished_at"))}</dd>
<dt>Modelo</dt><dd>{e(run.get("model") or "—")}</dd>
<dt>Duração</dt><dd>{duration(run)}</dd>
{"".join(metrics)}</dl>"""


def _delivery_note(channel, status, error):
    if channel == "whatsapp" and error == "WhatsApp desconectado: reconecte a instância na Evolution API.":
        return "WhatsApp desconectado. Reconecte a instância na Evolution API."
    if status in ("uncertain", "sending"):
        return "Confirme o recebimento no destino antes de repetir a entrega."
    if channel == "whatsapp" and (
        error == "Evolution API indisponível ao consultar conexão."
        or re.fullmatch(r"Evolution API: HTTP [45][0-9]{2} ao consultar conexão", error or "")
    ):
        return "Falha ao verificar a conexão do WhatsApp na Evolution API."
    api = "Evolution API" if channel == "whatsapp" else "Telegram"
    if status == "failed" and re.fullmatch(rf"{api}: HTTP [45][0-9]{{2}}", error or ""):
        return f"{api} recusou o envio."
    return "Falha de entrega." if status == "failed" else ""


def home_view(overview, token, allow_actions, report):
    edition = overview.get("latest_edition")
    recent = '<p class="muted">Nenhuma edição registrada.</p>'
    if edition:
        recent = (f'<p>{badge(edition.get("status"))}</p><p>{when(edition.get("created_at"))}</p>'
                  f'<a class="button secondary" href="{edition_href(edition)}">Abrir edição</a>')
    channels = overview.get("channels") or {}
    cards = []
    for key, label in CHANNELS.items():
        channel = channels.get(key) or {}
        parts = ""
        if type(channel.get("total")) is int and channel["total"]:
            parts = f"<dt>Partes aceitas</dt><dd>{number(channel.get('accepted'))} de {number(channel['total'])}</dd>"
        note = _delivery_note(key, channel.get("status"), channel.get("error"))
        cards.append(f"""<article class="card min-w-0 rounded-xl! border-slate-200! shadow-sm!"><h3>{label}</h3><p>{badge(channel.get("status"))}</p>
<dl class="facts"><dt>Último resultado</dt><dd>{when(channel.get("last_at"))}</dd>{parts}</dl>
{f'<p class="muted">{e(note)}</p>' if note else ''}</article>""")
    preview = action_form("preview", token, ACTIONS["preview"]) if allow_actions else ""
    return f"""<div class="strip rounded-xl border! border-orange-200! bg-orange-50 px-4! py-3!"><p><strong>Próximo horário</strong> {when(overview.get("next_run"))}</p>{preview}</div>
{analytics_view(report)}
<div class="report-heading operation-heading"><h2>Última operação</h2></div>
<div class="grid grid-cols-1! gap-4! md:grid-cols-2!"><section class="card min-w-0 rounded-xl! border-slate-200! shadow-sm!"><h2>Última execução</h2>{_run_summary(overview.get("latest_run"))}</section>
<section class="card min-w-0 rounded-xl! border-slate-200! shadow-sm!"><h2>Última edição</h2>{recent}</section></div>
<section><h2>Último resultado por canal</h2><div class="grid grid-cols-1! gap-4! md:grid-cols-2!">{"".join(cards)}</div></section>"""


def history_view(editions, filters):
    fields = "".join(
        f'<label>{label}<input type="{kind}" name="{name}" value="{e(filters[key])}"{extra}></label>'
        for name, key, label, kind, extra in (
            ("q", "query", "Busca", "search", ' maxlength="160"'),
            ("tag", "tag", "Tema", "text", ' maxlength="60"'),
            ("date_from", "date_from", "De", "date", ""),
            ("date_to", "date_to", "Até", "date", ""),
        )
    )
    table = ""
    if editions:
        rows = "".join(f"""<tr><td><a href="{edition_href(edition)}">{when(edition.get("created_at"))}</a></td>
<td>{badge(edition.get("status"))}</td>
<td>{e(edition.get("model") or "—")}</td></tr>""" for edition in editions)
        table = (f'<div class="table rounded-xl! border-slate-200! shadow-sm!"><table><thead><tr><th scope="col">Edição (Brasília)</th>'
                 f'<th scope="col">Estado</th><th scope="col">Modelo</th></tr></thead><tbody>{rows}</tbody></table></div>')
    else:
        table = '<p class="card muted">Nenhuma edição encontrada.</p>'
    return f"""<form class="filters card rounded-xl! border-slate-200! shadow-sm!" method="get" action="/historico">
{fields}<button>Filtrar</button><a href="/historico">Limpar</a></form>{table}"""


def _safe_url(url):
    if not isinstance(url, str) or any(char.isspace() or ord(char) < 32 for char in url) or "\\" in url:
        return ""
    try:
        parsed = urlsplit(url)
        if parsed.scheme in ("http", "https") and parsed.hostname and parsed.username is None:
            return e(url)
    except ValueError:
        pass
    return ""


def _article(item, source=None):
    post, summary, comment = (item.get(key) or {} for key in ("post", "summary", "comment"))
    url = _safe_url(post.get("url"))
    links = [f'<a href="{url}" rel="noopener noreferrer">Notícia</a>'] if url else []
    post_id = post.get("id")
    if str(post_id).isascii() and str(post_id).isdecimal():
        links.append(f'<a href="https://news.ycombinator.com/item?id={e(post_id)}" rel="noopener noreferrer">Discussão</a>')
    if source:
        links.append(f'<a href="{edition_href(source)}">Edição de {when(source.get("created_at"))}</a>')
    tags = "".join(f'<span class="tag">{e(tag)}</span>' for tag in summary.get("tags") or [])
    new = '<span class="tag">Nova</span>' if item.get("is_new") else ""
    score = f'<span>{number(post.get("score"))} pontos</span>' if type(post.get("score")) is int else ""
    rank = f'<span>#{number(item.get("rank"))}</span>' if type(item.get("rank")) is int and not source else ""
    conversation = ""
    if comment.get("summary"):
        tone = f' · {e(comment["tone"])}' if comment.get("tone") else ""
        conversation = f'<div class="conversation"><strong>Comunidade{tone}</strong><p>{e(comment["summary"])}</p></div>'
    return f"""<article class="card story min-w-0 rounded-xl! border-slate-200! shadow-sm!"><div class="meta">{rank}{score}{new}{tags}</div>
<h3>{e(post.get("title") or "Sem título")}</h3>
<p>{e(summary.get("tldr") or "Resumo indisponível.")}</p>{conversation}
<div class="meta">{"".join(links)}</div></article>"""


def can_retry(parts):
    states = {part.get("status") for part in parts}
    return bool(states.intersection(("failed", "pending"))
                and not states.intersection(("uncertain", "sending")))


def _channel_preview(preview):
    panels = []
    for channel, label in CHANNELS.items():
        parts = preview.get(channel, [])
        if not isinstance(parts, list) or not parts:
            continue
        blocks = []
        for index, part in enumerate(parts, 1):
            if isinstance(part, str):
                payload = e(part).replace("\r", "&#13;")
                blocks.append(f'<h3>Parte {index}</h3><pre><code>{payload}</code></pre>')
        if blocks:
            title = f"{label} (código-fonte HTML)" if channel == "telegram" else label
            panels.append(f'<details class="card preview"><summary>{e(title)}</summary>{"".join(blocks)}</details>')
    if not panels:
        return ""
    return f'<section><h2>Texto por canal</h2><div class="stack">{"".join(panels)}</div></section>'


def detail_view(edition, token, allow_actions):
    content = edition.get("content") or {}
    run_info = _run_summary(edition["run"]) if edition.get("run") else ""
    actions = []
    if allow_actions and edition.get("status") in DRAFT_STATUSES:
        actions.append(action_form("publish", token, ACTIONS["publish"], edition_id=edition["id"]))
    deliveries = []
    for channel, label in CHANNELS.items():
        parts = [entry for entry in edition.get("deliveries") or [] if entry.get("channel") == channel]
        if not parts:
            continue
        if allow_actions and can_retry(parts):
            actions.append(action_form("retry", token, f"Repetir entrega no {label}",
                                       edition_id=edition["id"], channel=channel))
        rows = []
        for part in parts:
            note = _delivery_note(channel, part.get("status"), part.get("error"))
            note_html = f'<p class="muted">{e(note)}</p>' if note else ""
            rows.append(f"""<tr><td>{number(part.get("part"))}</td>
<td>{badge(part.get("status"))}{note_html}</td><td>{number(part.get("attempts"))}</td></tr>""")
        deliveries.append(f"""<article class="card min-w-0 rounded-xl! border-slate-200! shadow-sm!"><h3>{label}</h3><div class="table rounded-xl! border-slate-200! shadow-sm!">
<table><thead><tr><th scope="col">Parte</th><th scope="col">Estado</th><th scope="col">Tentativas</th></tr></thead>
<tbody>{"".join(rows)}</tbody></table></div></article>""")
    if not deliveries:
        deliveries.append('<p class="muted">Sem entregas registradas para esta edição.</p>')
    novelty = content.get("novelty") or {}
    novelty_text = ""
    if type(novelty.get("new")) is int and type(novelty.get("returning")) is int:
        novelty_text = f'<p>{number(novelty["new"])} novas · {number(novelty["returning"])} de edições anteriores</p>'
    stories = "".join(_article(item) for item in content.get("items") or [])
    return f"""<div class="strip rounded-xl border! border-orange-200! bg-orange-50 px-4! py-3!"><p>{when(edition.get("created_at"))} {badge(edition.get("status"))}</p>
<div class="actions">{"".join(actions)}</div></div>
<section class="card min-w-0 rounded-xl! border-slate-200! shadow-sm!"><h2>Resumo da edição</h2><p class="intro">{e(content.get("intro") or "Sem introdução.")}</p>{novelty_text}</section>
<section><h2>Notícias</h2><div class="stack">{stories or '<p class="muted">Sem notícias nesta edição.</p>'}</div></section>
{_channel_preview(content.get("preview") or {})}
<section><h2>Entregas</h2><div class="grid grid-cols-1! gap-4! md:grid-cols-2!">{"".join(deliveries)}</div></section>
{f'<section class="card min-w-0 rounded-xl! border-slate-200! shadow-sm!"><h2>Execução</h2>{run_info}</section>' if run_info else ''}"""


def weekly_view(backend, records):
    seen, stories = set(), []
    for record in records:
        edition = backend.get_edition(record["id"])
        if not edition:
            continue
        for item in (edition.get("content") or {}).get("items") or []:
            post = item.get("post") or {}
            identity = post.get("id") or post.get("url") or post.get("title")
            if identity not in seen:
                seen.add(identity)
                stories.append(_article(item, source=edition))
    return f"""<p class="muted">Notícias das edições dos últimos sete dias.</p>
<section><h2>Notícias</h2><div class="stack">{"".join(stories) or '<p class="card muted">Nenhuma notícia no período.</p>'}</div></section>"""


def settings_view(data, token, allow_actions):
    config, providers = data["config"], data["providers"]
    configured = data["configured"]
    flags = {True: "Configurada", False: "Ausente", None: "Sem verificação"}
    credentials = "".join(
        f"<dt>{e(label)}</dt><dd>{flags.get(configured.get(key), 'Sem verificação')}</dd>"
        for key, label in {**{key: value["label"] for key, value in providers.items()}, **CHANNELS}.items()
    )
    active = f'{config.get("llm_provider", "")}|{config.get("llm_model", "")}'
    options = []
    for key, provider in providers.items():
        models = []
        for model in provider.get("models", []):
            value = f'{key}|{model["id"]}'
            models.append(f'<option value="{e(value)}"{" selected" if value == active else ""}>{e(model["label"])}</option>')
        options.append(f'<optgroup label="{e(provider["label"])}">{"".join(models)}</optgroup>')
    model_label = "Modelo Gemini" if list(providers) == ["gemini"] else "Provedor e modelo"
    channels = "".join(
        f'<label class="checkbox"><input type="checkbox" name="{key}_enabled"'
        f'{" checked" if config.get(f"{key}_enabled") is True else ""}>{label}</label>'
        for key, label in CHANNELS.items()
    )
    return f"""<div class="grid grid-cols-1! gap-4! md:grid-cols-2!"><section class="card min-w-0 rounded-xl! border-slate-200! shadow-sm!"><h2>Geração e canais</h2>
<form method="post" action="/acao/settings">
<input type="hidden" name="csrf" value="{e(token) if allow_actions else ''}">
<input type="hidden" name="request_id" value="{secrets.token_hex(16)}">
<fieldset class="stack"{"" if allow_actions else " disabled"}>
<label>{model_label}<select name="model" required>{"".join(options)}</select></label>
<label>Notícias com pontuação acima de<input name="min_score" type="number" min="0" max="10000" value="{number(config.get("min_score"))}" required></label>
<label>Máximo de notícias<input name="max_posts" type="number" min="1" max="15" value="{number(config.get("max_posts"))}" required></label>
{channels}
{"<button>Salvar configuração</button>" if allow_actions else ""}
</fieldset></form></section>
<section class="card min-w-0 rounded-xl! border-slate-200! shadow-sm!"><h2>Credenciais</h2><dl class="facts">{credentials}</dl></section></div>"""


def _job_edition(job):
    result = job.get("result") or {}
    edition_id = result.get("edition_id")
    if type(edition_id) is int and edition_id > 0:
        return f'<a href="{edition_href({"id": edition_id})}">Abrir edição</a>'
    return "—"


def jobs_view(jobs, submitted):
    feedback = ""
    if submitted and any(str(job.get("id")) == submitted for job in jobs):
        feedback = '<p class="notice" role="status">Solicitação registrada na fila.</p>'
    if not jobs:
        return feedback + '<p class="card muted">Nenhuma ação registrada.</p>'
    rows = "".join(f"""<tr><td>{e(ACTIONS.get(job.get("action"), "Ação"))}</td>
<td>{badge(job.get("status"))}</td><td>{when(job.get("created_at"))}</td>
<td>{e(job.get("actor") or "—")}</td><td>{_job_edition(job)}</td></tr>""" for job in jobs)
    return f"""{feedback}<div class="table rounded-xl! border-slate-200! shadow-sm!"><table><thead><tr><th scope="col">Ação</th>
<th scope="col">Estado</th><th scope="col">Solicitada em (Brasília)</th>
<th scope="col">Autor</th><th scope="col">Edição</th></tr></thead><tbody>{rows}</tbody></table></div>"""
