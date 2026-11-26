"""Painel privado do HN FastDigest. Execute com python3 dashboard.py."""

import base64
import hashlib
import json
import os
import re
import secrets
import sqlite3
import time
from collections import OrderedDict
from datetime import date, datetime, timedelta
from html import escape
from http import HTTPStatus
from http.cookies import CookieError, SimpleCookie
from pathlib import Path
from urllib.parse import parse_qs, quote, urlencode, urlsplit
from wsgiref.simple_server import WSGIRequestHandler, make_server
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from dashboard_auth import protect

from dashboard_analytics import REPORT_WINDOWS
from dashboard_editorial import WINDOWS as EDITORIAL_WINDOWS, markdown_draft
from dashboard_assets.editorial import editorial_view
from dashboard_assets.views import (
    CHANNELS, DRAFT_STATUSES, SETTINGS_PENDING, HttpError, can_retry, detail_view, history_view, home_view, jobs_view,
    page, settings_view, weekly_view,
)

BRASILIA = ZoneInfo("America/Sao_Paulo")
EDITION_ID = re.compile(r"[1-9][0-9]{0,18}\Z")
REQUEST_ID = re.compile(r"[0-9a-f]{32}\Z")
STYLE = Path(__file__).with_name("dashboard_assets").joinpath("dashboard.css")
CHART_INTEGRITY = "sha384-b0GXujLkk9eYYSmcSfoyZbfyElGAQnDyY0skCHSG6w3JgTMFnz11ggrTAr7seu9f"
TAILWIND_URL = "https://cdn.jsdelivr.net/npm/@tailwindcss/browser@4.1.17"
TAILWIND_INTEGRITY = "sha384-LkHktCFpS+fBoOMK5nyyLPSepq0+mMDcyFbRwtjdRhniESKQr2zHISLMBizGu6zt"
TAILWIND_SCRIPT = (
    f'<script defer src="{TAILWIND_URL}" integrity="{TAILWIND_INTEGRITY}"'
    ' crossorigin="anonymous" referrerpolicy="no-referrer"></script>'
).encode("ascii")
MAX_FORM_BYTES = 100000


def _params(raw, limit):
    try:
        params = parse_qs(raw, keep_blank_values=True, max_num_fields=limit,
                          errors="strict")
    except ValueError:
        raise HttpError(400, "Os campos enviados são inválidos.") from None
    if any(len(values) != 1 for values in params.values()):
        raise HttpError(400, "Cada campo aceita apenas um valor.")
    return {name: values[0] for name, values in params.items()}


def _form(env, *, max_bytes=MAX_FORM_BYTES, max_fields=48):
    if env.get("CONTENT_TYPE", "").split(";", 1)[0].lower() != "application/x-www-form-urlencoded":
        raise HttpError(415, "Use o formulário do painel para enviar esta ação.")
    try:
        size = int(env.get("CONTENT_LENGTH") or "0")
    except ValueError:
        raise HttpError(400, "Formulário inválido.") from None
    if size < 1 or size > max_bytes:
        raise HttpError(400, "O tamanho do formulário é inválido.")
    raw = env["wsgi.input"].read(size)
    if len(raw) != size:
        raise HttpError(400, "Formulário incompleto.")
    try:
        return _params(raw.decode("ascii"), max_fields)
    except UnicodeError:
        raise HttpError(400, "A codificação do formulário é inválida.") from None


def _date_filter(value):
    if value:
        try:
            if date.fromisoformat(value).isoformat() == value:
                return value
        except ValueError:
            pass
        raise HttpError(400, "Informe as datas no formato AAAA-MM-DD.")
    return ""


def _filters(query):
    fields = _params(query, 8)
    if len(fields.get("q", "")) > 160 or len(fields.get("tag", "")) > 60:
        raise HttpError(400, "O termo de busca ou tema é longo demais.")
    date_from = _date_filter(fields.get("date_from", ""))
    date_to = _date_filter(fields.get("date_to", ""))
    if date_from and date_to and date_from > date_to:
        raise HttpError(400, "A data inicial deve vir antes da data final.")
    return {
        "query": fields.get("q", "").strip(),
        "tag": fields.get("tag", "").strip(),
        "date_from": date_from,
        "date_to": date_to,
    }


def _bounded_int(form, field, low, high, label):
    value = form.get(field, "")
    if not re.fullmatch(r"[0-9]{1,5}", value) or not low <= int(value) <= high:
        raise HttpError(400, f"Escolha um valor entre {low} e {high} para {label}.")
    return int(value)


def _config(form, providers):
    provider, separator, model = form.get("model", "").partition("|")
    if not separator or model not in {item["id"] for item in providers.get(provider, {}).get("models", [])}:
        raise HttpError(400, "Selecione um provedor e modelo disponíveis.")
    config = {
        "llm_provider": provider,
        "llm_model": model,
        "min_score": _bounded_int(form, "min_score", 0, 10000, "a pontuação mínima"),
        "max_posts": _bounded_int(form, "max_posts", 1, 15, "o máximo de notícias"),
    }
    for channel in CHANNELS:
        key = f"{channel}_enabled"
        if form.get(key, "") not in ("", "on"):
            raise HttpError(400, "Selecione os canais usando o formulário.")
        config[key] = form.get(key) == "on"
    if not any(config[f"{channel}_enabled"] for channel in CHANNELS):
        raise HttpError(400, "Mantenha pelo menos um canal ativo.")
    if "schedule_time" in form:
        days = [value.strip() for value in form.get("schedule_days", "").split(",")]
        if not all(re.fullmatch(r"[1-7]", day) for day in days) or len(set(days)) != len(days):
            raise HttpError(400, "Use os dias de 1 a 7, separados por vírgula.")
        if not re.fullmatch(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]", form["schedule_time"]):
            raise HttpError(400, "Escolha um horário válido para a agenda.")
        zone = form.get("schedule_timezone", "")
        try:
            ZoneInfo(zone)
        except (ValueError, ZoneInfoNotFoundError):
            raise HttpError(400, "Informe um fuso horário IANA válido.") from None
        config.update(schedule_days=sorted(map(int, days)), schedule_time=form["schedule_time"],
                      schedule_timezone=zone, schedule_paused=form.get("schedule_paused") == "on")
    if "extra_models" in form:
        try:
            config["extra_models"] = json.loads(form["extra_models"])
        except ValueError:
            raise HttpError(400, "Informe o catálogo adicional em JSON.") from None
    if "telegram_destination" in form:
        for channel in CHANNELS:
            config[channel + "_destination"] = form.get(channel + "_destination", "").strip()
        ids = form.get("telegram_admin_ids", "").strip()
        config["telegram_admin_ids"] = None if ids == "ambiente" else [
            item.strip() for item in ids.split(",") if item.strip()]
    if "radar_interval_hours" in form:
        config.update(radar_interval_hours=_bounded_int(form, "radar_interval_hours", 1, 24, "o intervalo do Radar"),
                      radar_daily_calls=_bounded_int(form, "radar_daily_calls", 0, 3, "o orçamento do Radar"),
                      radar_paused=form.get("radar_paused") == "on")
    if "prompt_intro" in form:
        import editorial_config

        try:
            values = {}
            for name, default in editorial_config.DEFAULTS.items():
                if type(default) is bool:
                    values[name] = form.get(name) == "on"
                elif type(default) is int:
                    values[name] = int(form.get(name, ""))
                elif type(default) is float:
                    values[name] = float(form.get(name, ""))
                else:
                    values[name] = form.get(name, "")
            editorial_config.validate(values)
        except ValueError as error:
            raise HttpError(400, str(error)) from None
        config.update(values)
    return config


def _check_origin(env):
    # Browsers send Origin on form POST. The CSRF token also protects clients
    # that omit that header.
    site = env.get("HTTP_SEC_FETCH_SITE")
    if site == "cross-site":
        raise HttpError(403, "Origem do formulário inválida.")
    origin = env.get("HTTP_ORIGIN")
    # A document loaded with a restrictive referrer policy may send an opaque
    # Origin. Require same-origin browser metadata and the usual CSRF check.
    if origin == "null" and site == "same-origin":
        return
    if origin:
        try:
            parsed = urlsplit(origin)
        except ValueError:
            raise HttpError(403, "Origem do formulário inválida.") from None
        if (parsed.scheme not in ("http", "https")
                or parsed.netloc != env.get("HTTP_HOST")
                or parsed.path or parsed.query or parsed.fragment):
            raise HttpError(403, "Origem do formulário inválida.")


def _mutation(backend, action, form, actor):
    request_id = form.get("request_id", "")
    if not REQUEST_ID.fullmatch(request_id):
        raise HttpError(400, "Abra o formulário novamente para criar uma solicitação válida.")
    args = {"request_id": request_id}
    if action in ("connection-check", "test-delivery"):
        args.update(target=form.get("target", ""), fingerprint=form.get("fingerprint", ""))
    if action in ("publish", "retry"):
        edition_id = form.get("edition_id", "")
        if not _valid_edition_id(edition_id):
            raise HttpError(400, "A edição indicada é inválida.")
        edition = backend.get_edition(edition_id)
        if edition is None:
            raise HttpError(404, "Edição não encontrada.")
        args["edition_id"] = edition_id
        if action == "publish":
            args["fingerprint"] = form.get("fingerprint", "")
        if action == "publish" and edition.get("status") not in DRAFT_STATUSES:
            raise HttpError(409, "Somente edições em prévia podem ser publicadas.")
        if action == "retry":
            channel = form.get("channel", "")
            if channel not in CHANNELS:
                raise HttpError(400, "Selecione um canal válido.")
            if not can_retry(part for part in edition.get("deliveries", []) if part.get("channel") == channel):
                raise HttpError(409, "Este canal não tem uma entrega disponível para repetição.")
            args["channel"] = channel
    if action in ("restore", "settings"):
        revision = form.get("expected_revision", "")
        if not re.fullmatch(r"[0-9]{1,18}", revision):
            raise HttpError(400, "Recarregue a revisão da configuração.")
        args["expected_revision"] = int(revision)
        if action == "restore":
            if not re.fullmatch(r"[0-9]{1,18}", form.get("restore_revision", "")):
                raise HttpError(400, "Selecione uma revisão válida.")
            args["restore_revision"] = int(form["restore_revision"])
        else:
            args["config"] = _config(form, backend.get_settings()["providers"])
    try:
        job_id = backend.submit(action, actor, args)
    except (ValueError, LookupError):
        raise HttpError(409, "A ação não está disponível para o estado atual.") from None
    target = "/configuracao" if action in ("settings", "restore") else "/jobs"
    return f"{target}?submitted={quote(str(job_id), safe='')}"


def _valid_edition_id(value):
    return EDITION_ID.fullmatch(value) and int(value) <= 2**63 - 1


def _editorial_report(backend, query):
    windows = {str(days): days for days in EDITORIAL_WINDOWS}
    days = _params(query, 2).get("dias", "7")
    if days not in windows:
        raise HttpError(400, "Selecione 7, 14 ou 30 dias.")
    return backend.editorial(windows[days])


def _read(backend, path, query, csrf, allow_actions, radar_enabled=False, save_draft=None, radar_since=0, allow_preview=False):
    if path in ("/newsletter", "/newsletter/pautas"):
        report = _editorial_report(backend, query)
        return "Newsletter", editorial_view(report, save_draft(report) if save_draft and report["posts"] else None)
    if radar_enabled and (path == "/radar" or path == "/radar/comparar" or path.startswith("/radar/sinal/")):
        from dashboard_assets.radar import RADAR_PERIODS, radar_view, radar_signal_view, radar_compare_view

        if path == "/radar/comparar":
            try:
                compared = parse_qs(query, keep_blank_values=True, max_num_fields=4)
            except ValueError:
                raise HttpError(400, "Selecione dois sinais.") from None
            selection = compared.pop("sinal", [])
            if len(selection) != 2 or len(set(selection)) != 2 or any(len(i) > 120 for i in selection):
                raise HttpError(400, "Selecione dois sinais diferentes para comparar.")
            query = urlencode([(key, item) for key, items in compared.items() for item in items])
        params = _params(query, 4)
        days_value = params.get("dias", "7")
        theme = params.get("tema", "").strip()
        if days_value not in {str(period) for period in RADAR_PERIODS}:
            raise HttpError(400, "Selecione 7, 30 ou 90 dias para o Radar.")
        if len(theme) > 80:
            raise HttpError(400, "O tema excede o limite de 80 caracteres.")
        days = int(days_value)
        report = backend.radar(days, theme if path == "/radar" else "")
        if path == "/radar":
            from dashboard_assets.radar_changes import visit_view

            return "Radar", radar_view(report, days, theme) + visit_view(report, radar_since)
        by_id = {s["id"]: s for s in report.get("signals", [])}
        if path == "/radar/comparar":
            if any(key not in by_id for key in selection):
                raise HttpError(404, "Sinal não disponível neste período.")
            return "Comparação de sinais", radar_compare_view([by_id[key] for key in selection], days, theme)
        signal_id = path.removeprefix("/radar/sinal/")
        signal = by_id.get(signal_id)
        if not signal:
            wide = backend.radar(90, "")
            signal = next((s for s in wide.get("signals", []) if s["id"] == signal_id), None)
            if signal:
                signal = {**signal, "timeline": []}
            else:
                raise HttpError(404, "Sinal não encontrado.")
        page = params.get("pagina", "1")
        source = params.get("fonte", "")
        if not re.fullmatch(r"[1-9][0-9]{0,3}", page) or (source and not re.fullmatch(r"[0-9]{1,20}", source)):
            raise HttpError(400, "Seleção de fontes inválida.")
        return "Sinal · " + signal["title"], radar_signal_view(signal, report, days, theme, source, int(page))
    if path == "/":
        allowed = {str(days): days for days in REPORT_WINDOWS}
        selection = _params(query, 6).get("dias", "7")
        if selection not in allowed:
            raise HttpError(400, "Selecione 7, 30 ou 90 dias.")
        return "Visão geral", home_view(
            backend.overview(), csrf, allow_preview or allow_actions, backend.analytics(allowed[selection]),
        )
    if path == "/historico":
        filters = _filters(query)
        return "Histórico", history_view(backend.list_editions(**filters), filters)
    if path == "/semanal":
        theme = _params(query, 2).get("tema", "").strip()
        if len(theme) > 80:
            raise HttpError(400, "O tema excede o limite de 80 caracteres.")
        today = datetime.now(BRASILIA).date()
        records = backend.list_editions(date_from=(today - timedelta(days=6)).isoformat(),
                                        date_to=today.isoformat(), limit=50)
        return "Leitura da semana", weekly_view(backend, records, theme)
    if path == "/jobs":
        submitted = _params(query, 4).get("submitted", "")
        return "Fila", jobs_view(backend.list_jobs(), submitted)
    if path.startswith("/edicao/"):
        edition_id = path.removeprefix("/edicao/")
        if _valid_edition_id(edition_id):
            edition = backend.get_edition(edition_id)
            if edition is not None:
                return "Edição", detail_view(edition, csrf, allow_actions)
    raise HttpError(404, "Página não encontrada.")


def create_app(backend=None, *, username=None, password=None, allow_actions=None, allow_settings=None, newsletter=None,
               allow_preview=None, secure_cookie=None, credential_socket=None, session_clock=time.monotonic, session_ttl=8 * 3600):
    """Painel WSGI com login e sessão revogável, inclusive nos links legados."""
    if username is None:
        username = os.environ.get("HN_DASHBOARD_USER", "admin")
    if password is None:
        password = os.environ.get("HN_DASHBOARD_PASSWORD", "")
    if not username or ":" in username or not password:
        raise ValueError("Configure HN_DASHBOARD_USER e HN_DASHBOARD_PASSWORD.")
    if allow_actions is None:
        allow_actions = os.environ.get("HN_DASHBOARD_ACTIONS") == "1"
    if allow_settings is None:
        allow_settings = os.environ.get("HN_DASHBOARD_SETTINGS") == "1"
    if allow_preview is None:
        allow_preview = os.environ.get("HN_DASHBOARD_PREVIEW") == "1"
    allow_settings = allow_settings or allow_actions
    allow_preview = allow_preview or allow_actions
    if backend is None:
        from dashboard_backend import DashboardBackend

        backend = DashboardBackend(allow_actions=allow_actions, allow_settings=allow_settings, allow_preview=allow_preview)
    if newsletter is not None:
        from newsletter_studio import StaleEdit
        import newsletter_studio_web
        newsletter.initialize()
    style = b"\n".join([STYLE.read_bytes()] + [
        asset.read_bytes() for asset in sorted(STYLE.parent.glob("*_ux.css"))
    ])
    css_hash = base64.b64encode(hashlib.sha256(style).digest()).decode('ascii')
    chart_init = STYLE.with_name('charts.js').read_bytes()
    chart_hash = base64.b64encode(hashlib.sha256(chart_init).digest()).decode('ascii')
    chart_scripts = (f'<script defer crossorigin="anonymous" integrity="{CHART_INTEGRITY}" '
                     'src="https://cdn.jsdelivr.net/npm/chart.js@4.4.9/dist/chart.umd.min.js"></script>').encode()
    chart_scripts += b'<script>' + chart_init + b'</script>'
    stylesheet = b'<style>' + style + b'</style>'

    drafts = OrderedDict()

    def save_draft(report):
        key = secrets.token_urlsafe(24)
        drafts[key] = (time.monotonic(), report["end"], report["days"], markdown_draft(report).encode("utf-8"))
        while len(drafts) > 64:
            drafts.popitem(last=False)
        return key

    def app(env, start_response, csrf):
        headers = [
            ("Cache-Control", "no-store"),
            ("Content-Security-Policy", f"default-src 'none'; style-src 'sha256-{css_hash}'; style-src-elem 'unsafe-inline'; script-src '{TAILWIND_INTEGRITY}' '{CHART_INTEGRITY}' 'sha256-{chart_hash}'; form-action 'self'; frame-ancestors 'none'; base-uri 'none'"),
            ("X-Content-Type-Options", "nosniff"),
            ("X-Frame-Options", "DENY"),
            ("Referrer-Policy", "same-origin"),
        ]
        code, content_type = 200, "text/html; charset=utf-8"
        path, method = env["PATH_INFO"], env["REQUEST_METHOD"]
        radar_enabled = False
        try:
            try:
                radar_enabled = bool(getattr(backend, "radar_enabled", False))
            except OSError:
                pass
            query = env.get("QUERY_STRING", "")
            studio_route = newsletter is not None and (
                (path == "/newsletter" and "dias" not in _params(query, 5))
                or path.startswith(("/newsletter/serie/", "/newsletter/edicao/"))
                or path in ("/newsletter/criar", "/newsletter/duplicar")
            )
            if studio_route:
                try:
                    if method == "POST":
                        _check_origin(env)
                        form = _form(env, max_bytes=400000, max_fields=80)
                        if not secrets.compare_digest(form.get("csrf", "").encode("utf-8"), csrf.encode("ascii")):
                            raise HttpError(403, "Abra o formulário novamente para concluir a ação.")
                        result = newsletter_studio_web.post(newsletter, backend, path, form, csrf, username)
                    elif method in ("GET", "HEAD"):
                        result = newsletter_studio_web.get(newsletter, path, _params(query, 5), csrf)
                    else:
                        raise HttpError(405, "Método indisponível.")
                except StaleEdit as error:
                    raise HttpError(409, str(error)) from None
                except (ValueError, KeyError) as error:
                    raise HttpError(400, str(error) if isinstance(error, ValueError) else "Formulário incompleto.") from None
                code, content_type = result.status, result.content_type
                if result.location:
                    headers.append(("Location", result.location))
                if result.attachment:
                    headers.append(("Content-Disposition", f'attachment; filename="{result.attachment}"'))
                if path.endswith("/preview"):
                    headers = [(k, v) for k, v in headers if k not in ("Content-Security-Policy", "X-Frame-Options")]
                    headers.extend([
                        ("Content-Security-Policy", "default-src 'none'; style-src 'unsafe-inline'; frame-ancestors 'self'; base-uri 'none'; form-action 'none'"),
                        ("X-Frame-Options", "SAMEORIGIN"),
                    ])
                if result.iframe:
                    headers = [(k, v + "; frame-src 'self'" if k == "Content-Security-Policy" else v) for k, v in headers]
                body = result.body
                if not result.attachment and not result.location and not path.endswith("/preview"):
                    body = page(result.title, body, path, allow_actions, allow_settings, radar_enabled=radar_enabled, logout_csrf=csrf)
                if isinstance(body, str):
                    body = body.encode("utf-8")
            elif method == "POST" and path == "/acao/rotate-credential":
                from credential_store import send_rotation

                if not allow_settings or not credential_socket:
                    raise HttpError(403, "Troca de credenciais indisponível.")
                _check_origin(env)
                form = _form(env, max_bytes=8000, max_fields=3)
                if not secrets.compare_digest(form.get("csrf", "").encode("utf-8"), csrf.encode("ascii")):
                    raise HttpError(403, "Abra o formulário novamente.")
                try:
                    send_rotation(credential_socket, form.get("key", ""), form.get("value", ""), username)
                except (OSError, ValueError):
                    raise HttpError(503, "Troca sem confirmação. Confira a integração e tente novamente se necessário.") from None
                code, body = 303, b""
                headers.append(("Location", "/admin?credential=updated"))
            elif method == "POST" and path in ("/acao/preview", "/acao/publish", "/acao/retry", "/acao/settings", "/acao/restore", "/acao/connection-check", "/acao/test-delivery"):
                action = path.removeprefix("/acao/")
                if not (allow_settings if action in ("settings", "restore", "connection-check") else allow_preview if action == "preview" else allow_actions):
                    raise HttpError(403, "O painel está em modo leitura.")
                form = None
                try:
                    _check_origin(env)
                    form = _form(env)
                    if not secrets.compare_digest(form.get("csrf", "").encode("utf-8"), csrf.encode("ascii")):
                        if action == "settings":
                            if env.get("HTTP_SEC_FETCH_SITE") != "same-origin" and not env.get("HTTP_ORIGIN"):
                                form = None
                            raise HttpError(403, "A confirmação expirou. Revise os campos e salve novamente.")
                        raise HttpError(403, "Abra o formulário novamente para concluir a ação.")
                    if action == "settings" and form.get("editorial_example") == "1":
                        from editorial_config import example

                        data = backend.get_settings()
                        config = _config(form, data["providers"])
                        content = settings_view(data, csrf, allow_settings, form=form)
                        content += '<section class="card"><h2>Exemplo editorial</h2><pre>' + escape(example(config)) + '</pre></section>'
                        body = page("Exemplo editorial", content, "/admin", allow_actions, allow_settings,
                                    radar_enabled=radar_enabled, logout_csrf=csrf).encode("utf-8")
                        body = body.replace(b'<link rel="stylesheet" href="/painel.css">', stylesheet + TAILWIND_SCRIPT, 1)
                        start_response("200 OK", headers + [("Content-Type", content_type),
                                                            ("Content-Length", str(len(body)))])
                        return [body]
                    location = _mutation(backend, action, form, username)
                except (HttpError, sqlite3.OperationalError) as error:
                    if action != "settings":
                        raise
                    if isinstance(error, HttpError):
                        code, message = error.status, str(error)
                    else:
                        code, message = 503, "A fila está indisponível. Tente salvar novamente em instantes."
                    content = settings_view(backend.get_settings(), csrf, allow_settings, form=form, error=message)
                    body = page("Configuração", content, "/configuracao", allow_actions, allow_settings,
                                radar_enabled=radar_enabled, logout_csrf=csrf).encode("utf-8")
                else:
                    code, body = 303, b""
                    headers.append(("Location", location))
            elif method in ("GET", "HEAD"):
                if path in ("/admin", "/configuracao"):
                    params = _params(query, 4)
                    submitted = params.get("submitted", "")
                    if submitted and not _valid_edition_id(submitted):
                        raise HttpError(400, "Solicitação inválida.")
                    job = backend.get_settings_job(int(submitted)) if submitted else None
                    check = params.get("check", "0")
                    auto_check = bool(job and job["status"] in SETTINGS_PENDING and check in ("0", "1", "2", "3"))
                    if auto_check:
                        headers.append(("Refresh", f"2; url=/configuracao?submitted={submitted}&check={int(check) + 1}"))
                    error = "Solicitação de configuração não encontrada." if submitted and job is None else None
                    content = settings_view(backend.get_settings(), csrf, allow_settings, job, error=error, allow_delivery=allow_actions)
                    if path == "/admin" and (radar_enabled or newsletter is not None):
                        from dashboard_assets.admin import routines_status

                        radar_status = backend.radar(7, "") if radar_enabled else None
                        content += routines_status(backend.get_settings()["config"], radar_status, newsletter)
                    if allow_settings and credential_socket:
                        from dashboard_assets.admin import credential_controls

                        content += credential_controls(csrf, params.get("credential") == "updated")
                    if allow_preview:
                        from dashboard_assets.views import action_form
                        content += '<section class="card"><h2>Prévia do digest</h2><p>Gera uma edição para leitura sem enviar mensagens.</p>' + action_form("preview", csrf, "Gerar prévia") + '</section>'
                    body = page("Administração" if path == "/admin" else "Configuração", content, path, allow_actions, allow_settings,
                                radar_enabled=radar_enabled, logout_csrf=csrf).encode("utf-8")
                elif path == "/radar/visto" and radar_enabled:
                    at = backend.radar(7, "").get("generated_at")
                    if method == "GET" and type(at) is int:
                        headers.append(("Set-Cookie", f"hn_radar_seen={at}; Path=/radar; Max-Age=604800; Secure; HttpOnly; SameSite=Lax"))
                    code, body = 303, b""
                    headers.append(("Location", "/radar"))
                elif path == "/painel.css":
                    content_type, body = "text/css; charset=utf-8", style
                elif path == "/newsletter.md":
                    query = env.get("QUERY_STRING", "")
                    key = _params(query, 2).get("versao")
                    if key:
                        frozen = drafts.get(key)
                        if frozen is None or time.monotonic() - frozen[0] > 3600:
                            raise HttpError(410, "Esta versão expirou. Volte à Newsletter para revisar um novo rascunho.")
                        _, end, days, body = frozen
                    else:
                        report = _editorial_report(backend, query)
                        end, days = report["end"], report["days"]
                        body = markdown_draft(report).encode("utf-8")
                    content_type = "text/markdown; charset=utf-8"
                    headers.append(("Content-Disposition", f'attachment; filename="hn-fastdigest-{end}-{days}d.md"'))
                else:
                    try:
                        cookies = SimpleCookie(env.get("HTTP_COOKIE", ""))
                        radar_since = int(cookies["hn_radar_seen"].value) if "hn_radar_seen" in cookies else 0
                    except (ValueError, CookieError):
                        radar_since = 0
                    title, content = _read(backend, path, query, csrf, allow_actions, radar_enabled, save_draft, radar_since, allow_preview)
                    body = page(title, content, path, allow_actions, allow_settings, radar_enabled=radar_enabled, logout_csrf=csrf).encode("utf-8")
            else:
                headers.append(("Allow", "GET, HEAD, POST"))
                raise HttpError(405, "Método indisponível nesta página.")
        except HttpError as error:
            code = error.status
            body = page(f"Erro {code}", f"<p>{escape(str(error))}</p>", path, allow_actions, allow_settings, radar_enabled=radar_enabled, logout_csrf=csrf).encode("utf-8")
        except Exception:
            code = 500
            body = page("Painel indisponível", "<p>Não foi possível carregar os dados ou concluir a ação.</p>",
                        path, allow_actions, allow_settings, radar_enabled=radar_enabled, logout_csrf=csrf).encode("utf-8")

        if content_type.startswith('text/html') and body:
            body = body.replace(b'<link rel="stylesheet" href="/painel.css">', stylesheet + TAILWIND_SCRIPT + (chart_scripts if path == "/" and code == 200 else b""), 1)
        headers.extend([("Content-Type", content_type), ("Content-Length", str(len(body)))])
        start_response(f"{code} {HTTPStatus(code).phrase}", headers)
        return [] if method == "HEAD" else [body]

    return protect(app, username, password, parse_form=_form, check_origin=_check_origin,
                   secure_cookie=secure_cookie, clock=session_clock, ttl=session_ttl)


class QuietRequestHandler(WSGIRequestHandler):
    def log_message(self, format, *args):
        # Request targets may contain private search terms and identifiers.
        pass


def main():
    port = int(os.environ.get("HN_DASHBOARD_PORT", "8796"))
    if not 1 <= port <= 65535:
        raise ValueError("HN_DASHBOARD_PORT deve estar entre 1 e 65535.")
    with make_server("127.0.0.1", port, create_app(), handler_class=QuietRequestHandler) as server:
        print(f"HN FastDigest em http://127.0.0.1:{port}", flush=True)
        server.serve_forever()


if __name__ == "__main__":
    main()
