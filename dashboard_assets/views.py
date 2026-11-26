"""Renderização HTML do painel. Todo valor dinâmico é escapado."""

import json
import re
import secrets
from datetime import datetime
from html import escape
from urllib.parse import quote, urlencode, urlsplit
from zoneinfo import ZoneInfo

from dashboard_assets.analytics import analytics_view
from dashboard_assets.feedback import DRAFT, ERROR, SUCCESS, WAITING, WARNING, emoji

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
STATUS_TONES = {
    "accepted": "good", "completed": "good", "published": "good", "succeeded": "good",
    "degraded": "warn", "draft_degraded": "warn", "interrupted": "warn", "partial": "warn",
    "uncertain": "warn", "unconfigured": "warn", "failed": "bad", "unavailable": "bad",
    "pending": "pending", "queued": "pending", "running": "pending", "sending": "pending",
    "publishing": "pending", "draft": "draft",
}
STATUS_EMOJIS = {"good": SUCCESS, "warn": WARNING, "bad": ERROR, "pending": WAITING, "draft": DRAFT}
ACTIONS = {"preview": "Gerar prévia", "publish": "Publicar edição",
           "retry": "Repetir entrega", "settings": "Salvar configuração",
           "telegram_digest": "Enviar resumo pelo Telegram", "connection-check": "Verificar integração",
           "test-delivery": "Enviar teste de integração"}
DRAFT_STATUSES = ("draft", "draft_degraded")
ORIGINS = {"cli": "Linha de comando", "timer": "Agendamento", "dashboard": "Painel",
           "worker": "Fila do painel", "bot": "Bot", "scheduled": "Agendamento",
           "preview": "Prévia", "manual": "Execução manual", "telegram": "Telegram"}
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
    tone = STATUS_TONES.get(status, "neutral")
    return f'<span class="status {tone}">{emoji(STATUS_EMOJIS.get(tone))}{e(STATUS.get(status, "Sem estado"))}</span>'


def number(value):
    return e(value) if type(value) is int else "—"


def edition_href(edition):
    return "/edicao/" + quote(str(edition.get("id", "")), safe="")


def action_form(action, token, label, **fields):
    inputs = {"csrf": token, "request_id": secrets.token_hex(16), **fields}
    hidden = "".join(f'<input type="hidden" name="{e(key)}" value="{e(value)}">'
                     for key, value in inputs.items())
    return f'<form method="post" action="/acao/{action}">{hidden}<button>{e(label)}</button></form>'


def page(title, content, path, allow_actions, allow_settings=False, *, radar_enabled=False, logout_csrf=None):
    links = (("/", "Visão geral"), ("/historico", "Histórico"), ("/semanal", "Semanal"),
             ("/admin", "Administração"), ("/jobs", "Fila"))
    if radar_enabled:
        links = (*links, ("/radar", "Radar"))
    links = (*links, ("/newsletter", "Newsletter"))
    nav = "".join(f'<a href="{href}"{" aria-current=page" if href == path or (href == "/newsletter" and path.startswith("/newsletter/")) else ""}>{label}</a>'
                  for href, label in links)
    logout = (f'<form method="post" action="/admin/logout"><input type="hidden" name="csrf" '
              f'value="{e(logout_csrf)}"><button>Sair</button></form>') if logout_csrf else ""
    mode = "Ações habilitadas" if allow_actions else "Configuração editável" if allow_settings else "Modo leitura"
    return f"""<!doctype html>
<html lang="pt-BR"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>{e(title)} · HN FastDigest</title><link rel="stylesheet" href="/painel.css"></head>
<body><a class="skip" href="#main">Ir para o conteúdo</a>
<header class="masthead border-b-orange-200! shadow-sm!"><div class="wrap bar max-w-6xl! gap-y-3!">
<a href="/" class="brand text-lg! tracking-tight!"><span aria-hidden="true">HN</span> FastDigest</a>
<nav aria-label="Navegação principal">{nav}</nav><small class="mode rounded-full bg-slate-100 px-3 py-1 font-medium text-slate-700!">{mode}</small>{logout}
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
    content = (edition or {}).get("content") or {}
    readings = content.get("items") or []
    current = overview.get("edition_channels") or {}
    results = []
    if edition:
        for key, label in CHANNELS.items():
            channel = current.get(key) or {}
            status, accepted, total = channel.get("status"), channel.get("accepted", 0), channel.get("total", 0)
            note = _delivery_note(key, status, channel.get("error")) or ""
            if note.startswith("WhatsApp desconectado"):
                result = "Desconectado"
            elif total:
                result = f"{accepted}/{total} partes aceitas"
                if status != "accepted":
                    result += f" · {STATUS.get(status, 'Em avaliação')}"
            else:
                result = STATUS.get(status, "Sem envio")
            issue = ' class="home-issue"' if status in ("partial", "uncertain", "failed") else ""
            mark = emoji(STATUS_EMOJIS.get(STATUS_TONES.get(status)))
            results.append(f'<li><strong>{label}</strong><span{issue}>{mark}{e(result)}</span></li>')
    edition_body = '<p class="muted">Nenhuma edição disponível para leitura.</p>'
    if edition:
        count_label = "notícia" if len(readings) == 1 else "notícias"
        content_status = " · Conteúdo parcial" if content.get("degraded") is True else ""
        edition_body = (
            f'<p class="muted">{when(edition.get("created_at"))} · {len(readings)} {count_label}{content_status}</p>'
            f'<a class="button" href="{edition_href(edition)}">Abrir edição</a>'
            f'<ul class="home-delivery" aria-label="Entregas desta edição">{"".join(results)}</ul>'
        )
    preview = action_form("preview", token, ACTIONS["preview"]) if allow_actions else ""
    from dashboard_assets.admin import local_time
    zone = overview.get("timezone") or "America/Sao_Paulo"
    next_run = local_time(overview.get("next_run"), zone)
    latest = f"""<details class="card home-fold"><summary>{emoji("📰")}Última edição</summary><div class="home-latest">{edition_body}
<p class="muted">{emoji("📅")}Próximo envio previsto: <strong>{e(next_run)} {e(zone)}</strong></p>{preview}</div></details>"""

    items = []
    for item in readings[:3]:
        post = item.get("post") or {}
        summary = (item.get("summary") or {}).get("tldr") or ""
        title = e(post.get("title") or "Sem título")
        post_id = post.get("id")
        if type(post_id) is int and post_id > 0:
            title = f'<a href="https://news.ycombinator.com/item?id={post_id}">{title}</a>'
        items.append(f'<li><strong>{title}</strong><p>{e(summary)}</p></li>')
    signal = overview.get("brief_signal")
    signal_html = ""
    if signal:
        signal_url = "/radar/sinal/" + quote(str(signal["id"]), safe="") if signal.get("id") else "/radar"
        signal_html = (
            f'<div class="home-signal"><h3>Sinal do Radar: {e(signal.get("title"))}</h3>'
            f'<p>{e(signal.get("fact") or "Em acompanhamento.")}</p><a href="{signal_url}">Ver evidência</a></div>'
        )
    brief = ""
    if items or signal_html:
        intro = f'<p>{e(content["intro"])}</p>' if content.get("intro") else ""
        links = f'<ol class="home-readings">{"".join(items)}</ol>' if items else ""
        brief = f'<details class="card home-fold"><summary>Hoje em 90 segundos</summary><div class="home-brief">{intro}{links}{signal_html}</div></details>'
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
    return f"""{latest}{brief}
{analytics_view(report)}
<div class="report-heading operation-heading"><h2>Última operação</h2></div>
<section class="card min-w-0 rounded-xl! border-slate-200! shadow-sm!"><h2>Última execução</h2>{_run_summary(overview.get("latest_run"))}</section>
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
        table = (f'<div class="table reading-table rounded-xl! border-slate-200! shadow-sm!" tabindex="0" role="region" aria-label="Histórico de edições"><table><thead><tr><th scope="col">Edição (Brasília)</th>'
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
    return f'<section id="texto-por-canal"><h2>Texto por canal</h2><div class="stack">{"".join(panels)}</div></section>'


def detail_view(edition, token, allow_actions):
    content = edition.get("content") or {}
    run_info = _run_summary(edition["run"]) if edition.get("run") else ""
    revision = (edition.get("run") or {}).get("config_revision")
    active = ((edition.get("run") or {}).get("stats") or {}).get("active_config") or {}
    planned = ", ".join(label for key, label in CHANNELS.items() if active.get(key + "_enabled"))
    preview_info = (f'<p>Revisão da edição · {number(revision)} · Canais previstos · '
                    f'{e(planned or "Sem registro")}</p>')
    actions = []
    observed = edition.get("current_destinations") or {}
    current_channels = observed.get("channels") or {}
    fingerprint = observed.get("fingerprint", "")
    if allow_actions and edition.get("status") in DRAFT_STATUSES and current_channels:
        recipients = ", ".join(f"{CHANNELS[key]} {value}" for key, value in current_channels.items() if key in CHANNELS)
        actions.append(action_form("publish", token, f"Publicar em {recipients}", edition_id=edition["id"],
                                   fingerprint=fingerprint))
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
        deliveries.append(f"""<article class="card min-w-0 rounded-xl! border-slate-200! shadow-sm!"><h3>{label}</h3><div class="table reading-table rounded-xl! border-slate-200! shadow-sm!" tabindex="0" role="region" aria-label="Entregas no {label}">
<table><thead><tr><th scope="col">Parte</th><th scope="col">Estado</th><th scope="col">Tentativas</th></tr></thead>
<tbody>{"".join(rows)}</tbody></table></div></article>""")
    if not deliveries:
        deliveries.append('<p class="muted">Sem entregas registradas para esta edição.</p>')
    novelty = content.get("novelty") or {}
    novelty_text = ""
    if type(novelty.get("new")) is int and type(novelty.get("returning")) is int:
        novelty_text = f'<p>{number(novelty["new"])} novas · {number(novelty["returning"])} de edições anteriores</p>'
    stories = "".join(_article(item) for item in content.get("items") or [])
    shortcuts = [("noticias", "Notícias"), ("entregas", "Entregas")]
    preview = content.get("preview") or {}
    if preview.get("telegram") or preview.get("whatsapp"):
        shortcuts.insert(1, ("texto-por-canal", "Texto por canal"))
    if run_info:
        shortcuts.append(("execucao", "Execução"))
    jump_links = "".join(f'<a href="#{anchor}">{title}</a>' for anchor, title in shortcuts)
    channel_summaries = []
    for channel, label in CHANNELS.items():
        parts = [p for p in edition.get("deliveries") or [] if p.get("channel") == channel]
        if parts:
            accepted = sum(p.get("status") == "accepted" for p in parts)
            issue = next((_delivery_note(channel, p["status"], p.get("error")) for p in parts
                          if p.get("status") in ("failed", "sending", "uncertain")), "")
            count = f'{label}: {accepted}/{len(parts)} partes aceitas pela API'
            channel_summaries.append(f"{count}. {issue}" if issue else count)
    summary = " · ".join(channel_summaries) or "Nenhuma tentativa de entrega registrada."
    run_stats = (edition.get("run") or {}).get("stats") or {}
    state = ("Prévia" if edition.get("status") in DRAFT_STATUSES else
             "Resumo com dados parciais" if run_stats.get("degraded") else "Resumo disponível")
    return f"""<div class="strip rounded-xl border! border-orange-200! bg-orange-50 px-4! py-3!"><p>{when(edition.get("created_at"))} · {state}</p>
{preview_info}<div class="actions">{"".join(actions)}</div></div>
<p class="reading-status"><strong>Entregas desta edição</strong> · {e(summary)}</p>
<nav class="reading-jumps" aria-label="Nesta edição">{jump_links}</nav>
<section class="card min-w-0 rounded-xl! border-slate-200! shadow-sm!"><h2>Resumo da edição</h2><p class="intro">{e(content.get("intro") or "Sem introdução.")}</p>{novelty_text}</section>
<section id="noticias"><h2>Notícias</h2><div class="stack">{stories or '<p class="muted">Sem notícias nesta edição.</p>'}</div></section>
{_channel_preview(preview)}
<section id="entregas"><h2>Entregas</h2><div class="grid grid-cols-1! gap-4! md:grid-cols-2!">{"".join(deliveries)}</div></section>
{f'<section class="card min-w-0 rounded-xl! border-slate-200! shadow-sm!"><h2 id="execucao">Execução</h2>{run_info}</section>' if run_info else ''}"""


def weekly_view(backend, records, theme=""):
    seen, stories, topics = set(), [], {}
    for record in records:
        edition = backend.get_edition(record["id"])
        if not edition:
            continue
        for item in (edition.get("content") or {}).get("items") or []:
            post = item.get("post") or {}
            identity = post.get("id") or post.get("url") or post.get("title")
            if identity in seen:
                continue
            seen.add(identity)
            tags = {tag.casefold(): tag for tag in ((item.get("summary") or {}).get("tags") or ())
                    if isinstance(tag, str) and tag}
            for key, label in tags.items():
                topics.setdefault(key, label)
            stories.append((item, edition, tags))
    options = "".join(f'<option value="{e(label)}"{" selected" if key == theme.casefold() else ""}>{e(label)}</option>'
                      for key, label in sorted(topics.items()))
    if theme and theme.casefold() not in topics:
        options += f'<option value="{e(theme)}" selected>{e(theme)}</option>'
    selected = [row for row in stories if not theme or theme.casefold() in row[2]]
    featured = {}
    if not theme:
        for item, edition, tags in stories:
            for key in tags:
                if key not in featured:
                    featured[key] = (item, edition, tags[key])
                    break
            if len(featured) == 4:
                break
    highlights = "".join(
        f'<li><a href="/semanal?{urlencode({"tema": label})}">{e(label)}</a> · '
        f'<a href="{edition_href(edition)}">{e(item["post"]["title"])}</a></li>'
        for item, edition, label in featured.values()
    )
    spotlight = f'<section class="card"><h2>Destaques por tema</h2><ul>{highlights}</ul></section>' if highlights else ""
    cards = "".join(_article(item, source=edition) for item, edition, _ in selected)
    return f"""<p class="muted">Notícias das edições dos últimos sete dias.</p>
<form class="card reading-jumps" method="get" action="/semanal">
<label>Tema<select name="tema"><option value="">Todos os temas</option>{options}</select></label>
<button type="submit">Filtrar</button><a href="/semanal#lista-semanal">Ver lista completa</a></form>
{spotlight}
<section id="lista-semanal"><h2>Notícias ({len(selected)})</h2><div class="stack">{cards or '<p class="card muted">Nenhuma notícia no período.</p>'}</div></section>"""


_SETTINGS_FAILURES = {
    "A credencial do provedor ainda não está configurada no servidor.": "O provedor escolhido não tem credencial configurada.",
    "Ative um canal com credenciais configuradas no servidor.": "Ative pelo menos um canal com credenciais configuradas.",
    "Mantenha pelo menos um canal ativo.": "Mantenha pelo menos um canal ativo.",
    "Selecione um modelo válido do provedor.": "O modelo escolhido não está disponível no servidor.",
}
SETTINGS_PENDING = ("pending", "queued", "running")


def _settings_feedback(job):
    if not job:
        return ""
    status = job.get("status")
    if status == "completed":
        return f'<p class="notice" role="status">{emoji(SUCCESS)}Configuração aplicada.</p>'
    if status in SETTINGS_PENDING:
        return (f'<p class="notice settings-pending" role="status">{emoji(WAITING)}Aguardando aplicação pelo servidor. '
                f'<a href="/configuracao?submitted={int(job["id"])}&amp;check=4">Atualizar status</a> · '
                '<a href="/configuracao">Ver configuração ativa</a></p>')
    if status == "failed":
        reason = _SETTINGS_FAILURES.get(job.get("error"), "Verifique a configuração e tente novamente.")
        if re.fullmatch(r"Conflito de revisão\. Revisão aplicada [0-9]+\. Recarregue os valores\.", job.get("error") or ""):
            reason = job["error"]
        return f'<p class="notice settings-error" role="alert">{emoji(ERROR)}Configuração não aplicada. {e(reason)}</p>'
    return (f'<p class="notice settings-error" role="alert">{emoji(WARNING)}Aplicação incerta. '
            'Confira os valores ativos antes de salvar novamente.</p>')


def settings_view(data, token, allow_actions, job=None, *, form=None, error=None, allow_delivery=False):
    from dashboard_assets.admin import admin_status, editorial_controls, radar_controls, schedule_controls
    active, providers = data["config"], data["providers"]
    pending = bool(job and job.get("status") in SETTINGS_PENDING)
    config = active
    if job and (pending or job.get("status") == "failed") and job.get("config"):
        config = {**config, **job["config"]}
    selected = f'{config.get("llm_provider", "")}|{config.get("llm_model", "")}'
    if form is not None:
        from editorial_config import DEFAULTS as editorial_defaults
        if "prompt_intro" in form:
            config = {**config, **{name: form.get(name) == "on" if type(default) is bool else form.get(name, "")
                                  for name, default in editorial_defaults.items()}}
        selected = form.get("model", "")
        config = {**config, **{name: form[name] for name in ("min_score", "max_posts", "schedule_time",
                                                           "schedule_days", "schedule_timezone") if name in form}}
        config["schedule_paused"] = form.get("schedule_paused") == "on"
        config.update({f"{key}_enabled": form.get(f"{key}_enabled") == "on" for key in CHANNELS})
    configured = data["configured"]
    flags = {True: f"{emoji(SUCCESS)}Configurada", False: f"{emoji(WARNING)}Ausente"}
    credentials = "".join(
        f"<dt>{e(label)}</dt><dd>{flags.get(configured.get(key), 'Sem verificação')}</dd>"
        for key, label in {**{key: value["label"] for key, value in providers.items()}, **CHANNELS}.items()
    )
    options = []
    selected_available = False
    for key, provider in providers.items():
        models = []
        for model in provider.get("models", []):
            value = f'{key}|{model["id"]}'
            matches = value == selected
            selected_available |= matches
            models.append(f'<option value="{e(value)}"{" selected" if matches else ""}>{e(model["label"])}</option>')
        options.append(f'<optgroup label="{e(provider["label"])}">{"".join(models)}</optgroup>')
    if not selected_available:
        options.insert(0, '<option value="" selected disabled>Selecione um modelo disponível</option>')
    extras = e(form.get("extra_models", "") if form and "extra_models" in form
               else json.dumps(config.get("extra_models", {}), ensure_ascii=False))
    model_label = "Modelo Gemini" if list(providers) == ["gemini"] else "Provedor e modelo"
    channels = "".join(
        f'<label class="checkbox"><input type="checkbox" name="{key}_enabled"'
        f'{" checked" if config.get(f"{key}_enabled") is True else ""}>{label}</label>'
        for key, label in CHANNELS.items()
    )
    destinations = (data.get("destinations") or {}).get("channels") or {}
    destination_inputs = "".join(
        f'<label>Destino {label}<input name="{key}_destination" maxlength="80" '
        f'value="{e(form.get(key + "_destination", "") if form else config.get(key + "_destination", ""))}" '
        'placeholder="Usar destino do servidor"></label>' for key, label in CHANNELS.items())
    admin_ids = config.get("telegram_admin_ids")
    admin_value = form.get("telegram_admin_ids", "") if form else (
        "ambiente" if admin_ids is None else ", ".join(admin_ids))

    tests = ""
    if allow_actions:
        tests = "".join(action_form("connection-check", token, f"Verificar {label}", target=key)
                        for key, label in (("llm", "modelo ativo"), *CHANNELS.items()))
    if allow_delivery and data.get("destinations", {}).get("fingerprint"):
        fingerprint = data["destinations"]["fingerprint"]
        tests += "".join(action_form("test-delivery", token, f"Enviar teste a {label} {destinations[key]}",
                                     target=key, fingerprint=fingerprint)
                         for key, label in CHANNELS.items() if key in destinations)
    planned = ", ".join(f"{label} {destinations.get(key, '· destino sem observação')}"
                        for key, label in CHANNELS.items() if active.get(key + "_enabled"))
    alert = f'<p class="notice settings-error" role="alert">{emoji(WARNING)}{e(error)}</p>' if error else ""
    editable = allow_actions and not pending
    snapshot_label = "Revisão aplicada" if data.get("initialized", True) else "Valores provisórios · aguardando migração no host · revisão"
    button = '<button type="submit">Salvar configuração</button>' if editable else ""
    return f"""<div class="grid grid-cols-1! gap-4! md:grid-cols-2!"><section class="card min-w-0 rounded-xl! border-slate-200! shadow-sm!"><h2>{emoji("⚙️")}Geração e canais</h2>
{alert}{_settings_feedback(job)}
<p class="meta">{e(snapshot_label)} <strong>{e(data.get("revision", 0))}</strong> · Modelo ativo <code>{e(active.get("llm_model"))}</code></p>
<form method="post" action="/acao/settings">
<input type="hidden" name="csrf" value="{e(token) if allow_actions else ''}">
<input type="hidden" name="request_id" value="{secrets.token_hex(16)}">
<input type="hidden" name="expected_revision" value="{e(form.get('expected_revision', '') if form else data.get('revision', 0))}">
<fieldset class="stack"{"" if editable else " disabled"}>
<fieldset><legend>Inteligência artificial</legend><label>{model_label}<select name="model" required>{"".join(options)}</select></label>
<details><summary>Modelos adicionais</summary><label>Catálogo por provedor em JSON
<textarea name="extra_models" maxlength="26000" spellcheck="false">{extras}</textarea></label>
<p class="meta">Use o formato <code>{{"gemini": ["id-do-modelo"]}}</code>. Salve o catálogo antes de selecionar um modelo novo.</p></details></fieldset>
<fieldset class="stack"><legend>Seleção de notícias</legend>
<label>Notícias com pontuação acima de<input name="min_score" type="number" min="0" max="10000" value="{e(config.get("min_score"))}" required></label>
<label>Máximo de notícias por edição<input name="max_posts" type="number" min="1" max="15" value="{e(config.get("max_posts"))}" required></label>
</fieldset><fieldset class="stack"><legend>Canais e destinos</legend>
<p class="meta">Destinos ativos · {e(planned) or "Sem informação"}</p>
{channels}{destination_inputs}
<label>IDs de administradores do bot<input name="telegram_admin_ids" value="{e(admin_value)}" maxlength="650"></label>
<p class="meta">Separe os IDs por vírgula. Use “ambiente” para herdar as permissões do servidor.</p>
</fieldset>
{schedule_controls(config)}
{editorial_controls(config)}
{radar_controls(config, form)}
{button}
</fieldset></form></section>
<section class="card min-w-0 rounded-xl! border-slate-200! shadow-sm!"><h2>{emoji("🔑")}Credenciais</h2><p class="meta">Última observação disponível do host.</p><dl class="facts">{credentials}</dl>{tests}</section></div>{admin_status(data, token, allow_actions)}"""


def _job_edition(job):
    result = job.get("result") or {}
    edition_id = result.get("edition_id")
    if type(edition_id) is int and edition_id > 0:
        return f'<a href="{edition_href({"id": edition_id})}">Abrir edição</a>'
    return "—"


def jobs_view(jobs, submitted):
    feedback = ""
    if submitted and any(str(job.get("id")) == submitted for job in jobs):
        feedback = f'<p class="notice" role="status">{emoji(SUCCESS)}Solicitação registrada na fila.</p>'
    if not jobs:
        return feedback + '<p class="card muted">Nenhuma ação registrada.</p>'
    rows = "".join(f"""<tr><td>{e(ACTIONS.get(job.get("action"), "Ação"))}</td><td>{e(job.get("id"))}</td>
<td>{badge(job.get("status"))}</td><td>{when(job.get("created_at"))}</td>
<td>{e(job.get("actor") or "—")}</td><td>{e(job.get("error")) if job.get("error") else _job_edition(job)}</td></tr>""" for job in jobs)
    return f"""{feedback}<div class="table reading-table rounded-xl! border-slate-200! shadow-sm!" tabindex="0" role="region" aria-label="Fila de solicitações"><table><thead><tr><th scope="col">Ação</th><th scope="col">ID</th>
<th scope="col">Estado</th><th scope="col">Solicitada em (Brasília)</th>
<th scope="col">Autor</th><th scope="col">Resultado</th></tr></thead><tbody>{rows}</tbody></table></div>"""
