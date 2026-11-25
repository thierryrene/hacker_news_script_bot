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
