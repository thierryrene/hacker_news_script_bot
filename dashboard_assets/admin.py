"""Estado aplicado e observado do gerenciador."""
from datetime import datetime, timezone
from html import escape
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from dashboard_assets.views import action_form, badge, e, when

_FIELDS = {
    'llm_provider': 'Provedor', 'llm_model': 'Modelo', 'min_score': 'Nota mínima',
    'max_posts': 'Máximo de notícias', 'telegram_enabled': 'Telegram ativo',
    'whatsapp_enabled': 'WhatsApp ativo', 'schedule_days': 'Dias',
    'schedule_time': 'Horário', 'schedule_timezone': 'Fuso', 'schedule_paused': 'Pausa',
}


def local_time(value, zone):
    try:
        stamp = datetime.fromisoformat(value)
        if stamp.tzinfo is None:
            return '—'
        return stamp.astimezone(ZoneInfo(zone)).strftime('%d/%m/%Y %H:%M')
    except (TypeError, ValueError, ZoneInfoNotFoundError):
        return '—'


def admin_status(data, token, allow_settings):
    current = data.get('revision', 0)
    schedule = data.get('schedule') or {}
    zone = schedule.get('timezone') or data['config'].get('schedule_timezone')
    next_time = local_time(schedule.get('next_run'), zone)
    worker_seen = data.get('worker_seen')
    try:
        age = (datetime.now(timezone.utc) - datetime.fromisoformat(worker_seen)).total_seconds()
    except (ValueError, TypeError):
        age = None
    worker = ('Sem observação do worker.' if age is None else
              'Sem atualização recente do worker.' if age > 120 else 'Worker disponível.')
    worker += f' Última observação em {when(worker_seen)} (Brasília).' if worker_seen else ''
    last = schedule.get('last_occurrence')
    last_label = ''
    if isinstance(last, dict):
        last_label = f'<p>Última ocorrência · {e(last.get("status"))} {e(last.get("reason"))}</p>'
    overview = f'''<section class="card"><h2>Agenda no host</h2>
<p>Próxima ocorrência · {e(next_time)} {e(zone)} · Revisão observada {e(schedule.get("revision", "—"))}</p>
<p>Última consulta · {when(schedule.get("checked_at"))} (Brasília)</p>{last_label}
<p>{e(worker)}</p></section>'''

    requests = ''.join(
        f'<li><a href="/configuracao?submitted={int(job["id"])}">Solicitação #{int(job["id"])}</a> · '
        f'{e(job.get("actor"))} · {badge(job.get("status"))}</li>'
        for job in data.get('settings_jobs', [])
    )
    if requests:
        overview += f'<section class="card"><h2>Solicitações de configuração</h2><ul>{requests}</ul></section>'
    revisions = []
    for row in data.get('history', []):
        revision = row['revision']
        deltas = []
        for field, change in row.get('changes', {}).items():
            text = _FIELDS.get(field, field)
            if field in _FIELDS:
                text += f' · {change.get("before")} → {change.get("after")}'
            deltas.append(f'<li>{escape(text)}</li>')
        button = ''
        if allow_settings and revision != current:
            button = action_form('restore', token, f'Restaurar revisão {revision}', expected_revision=current,
                                 restore_revision=revision)
        revisions.append(f'<li><strong>Revisão {int(revision)}</strong> · {e(row.get("actor"))} '
                         f'({e(row.get("origin"))}) · {when(row.get("created_at"))} (Brasília)'
                         f'<ul>{"".join(deltas)}</ul>{button}</li>')
    if revisions:
        overview += f'<section class="card"><h2>Histórico de configuração</h2><ol>{"".join(revisions)}</ol></section>'
    return overview


def schedule_controls(config):
    days = config.get('schedule_days', list(range(1, 8)))
    if isinstance(days, list):
        days = ','.join(map(str, days))
    return f'''<fieldset class="stack"><legend>Agenda do digest</legend>
<label>Dias da semana (1 = segunda, 7 = domingo, separados por vírgula)
<input name="schedule_days" value="{e(days)}" required></label>
<label>Horário local <input name="schedule_time" type="time" value="{e(config.get("schedule_time", "08:00"))}" required></label>
<label>Fuso horário IANA <input name="schedule_timezone" value="{e(config.get("schedule_timezone", "America/Sao_Paulo"))}" required></label>
<label class="checkbox"><input name="schedule_paused" type="checkbox"{' checked' if config.get("schedule_paused") else ''}>Pausar agenda</label>
</fieldset>'''


def editorial_controls(config):
    from html import escape
    from editorial_config import DEFAULTS

    values = {**DEFAULTS, **config}
    fields = []
    for name, label in (('prompt_intro', 'Abertura'), ('prompt_post', 'Notícias'),
                        ('prompt_comment', 'Comentários')):
        fields.append(f'<label>{label}<textarea name="{name}" maxlength="2000" required>'
                      f'{escape(str(values[name]))}</textarea></label>')
    for name, label, maximum in (('header_template', 'Título ({count})', 160),
                                  ('section_template', 'Seção ({emoji}, {tag})', 100)):
        fields.append(f'<label>{label}<input name="{name}" value="{escape(str(values[name]))}" '
                      f'maxlength="{maximum}" required></label>')
    for name, label in (('show_intro', 'Mostrar abertura'), ('show_novelty', 'Mostrar novidades'),
                        ('show_sections', 'Mostrar seções')):
        checked = ' checked' if values[name] is True else ''
        fields.append(f'<label><input type="checkbox" name="{name}"{checked}>{label}</label>')
    for name, label, minimum, maximum, step in (
        ('comment_limit', 'Quantidade de comentários', 0, 5, '1'),
        ('comment_chars', 'Caracteres por comentário', 1, 400, '1'),
        ('excerpt_chars', 'Caracteres por trecho da notícia', 1, 1500, '1'),
        ('cache_ttl_days', 'Validade do cache em dias (0 mantém sem prazo)', 0, 36500, '1'),
        ('comment_refresh_growth', 'Fração de crescimento que renova comentários', 0, 10000, 'any'),
    ):
        fields.append(f'<label>{label}<input type="number" name="{name}" min="{minimum}" max="{maximum}" '
                      f'step="{step}" value="{escape(str(values[name]))}" required></label>')
    return ('<details><summary>Configuração editorial e cache</summary><div class="stack">'
            + ''.join(fields) + '<button type="submit" name="editorial_example" value="1">Ver exemplo sem salvar</button>'
            + '</div></details>')



def radar_controls(config, form):
    source = form if form and "radar_interval_hours" in form else config
    interval = str(source.get("radar_interval_hours", 2))
    options = "".join(f'<option value="{value}"{" selected" if interval == str(value) else ""}>{value}</option>'
                      for value in (1, 2, 3, 4, 6, 8, 12, 24))
    checked = " checked" if source.get("radar_paused") in (True, "on") else ""
    from html import escape

    calls = escape(str(source.get("radar_daily_calls", 3)))
    return f"""<fieldset><legend>Radar</legend>
<label>Intervalo em horas<select name="radar_interval_hours">{options}</select></label>
<label>Consultas à IA por dia<input type="number" min="0" max="3" name="radar_daily_calls" value="{calls}" required></label>
<label><input type="checkbox" name="radar_paused"{checked}>Pausar coleta</label>
<p class="meta">O coletor respeita a janela reservada ao digest.</p>
</fieldset>"""



def credential_controls(csrf, updated):
    from html import escape
    from credential_store import KEYS

    labels = {'GEMINI_API_KEY': 'Gemini', 'OPENAI_API_KEY': 'OpenAI',
              'ANTHROPIC_API_KEY': 'Anthropic', 'OPENROUTER_API_KEY': 'OpenRouter',
              'TELEGRAM_BOT_TOKEN': 'Token do Telegram', 'EVOLUTION_API_KEY': 'Evolution API'}
    options = ''.join(f'<option value="{key}">{labels[key]}</option>' for key in sorted(KEYS))
    notice = '<p role="status">Credencial substituída no host. Verifique a conexão para confirmar seu funcionamento.</p>' if updated else ''
    return f"""<section class="card"><h2>Substituir credencial</h2>{notice}
<form class="stack" method="post" action="/acao/rotate-credential">
<input type="hidden" name="csrf" value="{escape(csrf)}">
<label>Integração<select name="key">{options}</select></label>
<label>Novo valor<input type="password" name="value" maxlength="2048" autocomplete="new-password" required></label>
<button type="submit">Substituir credencial</button></form></section>"""



def routines_status(config, radar, newsletter):
    from datetime import datetime, timezone
    from html import escape
    from runtime_config import next_radar_collection

    now = datetime.now(timezone.utc)
    items = []
    if radar is not None:
        when = next_radar_collection(config, now)
        upcoming = when.strftime("%d/%m %H:%M %Z") if when else "Pausada ou sem horário disponível"
        at = radar.get("generated_at")
        latest = datetime.fromtimestamp(at, timezone.utc).strftime("%d/%m %H:%M UTC") if at else "Sem relatório"
        items.append(f'<li><a href="/radar">Radar</a> · Próxima coleta prevista {upcoming} · Último relatório {latest}</li>')
    if newsletter is not None:
        from newsletter_studio import next_run

        series = [item for item in newsletter.series() if item["config"]["enabled"]]
        upcoming = min((next_run(item, now) for item in series), default=None)
        label = upcoming.strftime("%d/%m %H:%M %Z") if upcoming else "Sem série ativa"
        items.append(f'<li><a href="/newsletter">Newsletter</a> · Próximo rascunho previsto {escape(label)}</li>')
    return '<section class="card"><h2>Rotinas</h2><ul>' + ''.join(items) + '</ul></section>'
