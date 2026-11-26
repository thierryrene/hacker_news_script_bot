"""Configuração compartilhada pelo agendamento, bot e painel."""

from copy import deepcopy
from datetime import datetime, time as local_time, timedelta, timezone
import json
import os
import re
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from credential_store import effective_environment
import settings
import editorial_config

CHANNELS = {
    'telegram': ('TELEGRAM_BOT_TOKEN', 'TELEGRAM_CHAT_ID'),
    'whatsapp': ('EVOLUTION_API_URL', 'EVOLUTION_API_KEY', 'EVOLUTION_API_INSTANCE', 'WHATSAPP_NUMBER'),
}
DEFAULTS = {
    **settings.DEFAULTS,
    **editorial_config.DEFAULTS,
    'min_score': 50,
    'max_posts': 15,
    'telegram_enabled': True,
    'whatsapp_enabled': True,
    'extra_models': {},
    'telegram_destination': '',
    'whatsapp_destination': '',
    'telegram_admin_ids': None,
    'schedule_days': [1, 2, 3, 4, 5, 6, 7],
    'schedule_time': '08:00',
    'schedule_timezone': 'America/Sao_Paulo',
    'schedule_paused': False,
    'radar_paused': False,
    'radar_interval_hours': 2,
    'radar_daily_calls': 3,
}


def _host_defaults():
    legacy = {}
    try:
        with open(settings.SETTINGS_PATH, encoding='utf-8') as file:
            legacy = json.load(file)
    except (OSError, ValueError):
        pass
    legacy = {key: legacy[key] for key in settings.DEFAULTS if isinstance(legacy, dict) and key in legacy}
    legacy = settings._merge_defaults(legacy) if legacy else {}
    return {**deepcopy(DEFAULTS), **editorial_config.host_defaults(), **legacy}


def migrate_config(store):
    return store.initialize_config(_host_defaults())


def snapshot(store):
    record = store.latest_config_record()
    if record:
        # Rows created before the host migration can still be partial.
        initialized = bool(record['initialized']) and set(DEFAULTS).issubset(record['config'])
        values = record['config'] if initialized else {**_host_defaults(), **record['config']}
        return {'config': values, 'revision': record['id'], 'initialized': initialized}
    return {'config': _host_defaults(), 'revision': 0, 'initialized': False}


def configuration(store, *, defaults=None):
    # The last run is historical evidence, never an authority on applied settings.
    return snapshot(store)['config']


def model_catalog(config, *, gemini_only=False, gemini_models=None):
    allowed = {}
    active_provider = config['llm_provider']
    active_model = config['llm_model']
    for key, provider in settings.PROVIDERS.items():
        if gemini_only and key not in ('gemini', active_provider):
            continue
        models = {item['id']: dict(item) for item in provider['models']}
        for model in config.get('extra_models', {}).get(key, []):
            models.setdefault(model, {'id': model, 'label': model})
        offered = list(models)
        if key == 'gemini' and gemini_models is not None:
            offered = [model for model in gemini_models if model in models]
        if gemini_only and key != 'gemini':
            offered = []
        if key == active_provider and active_model not in offered and active_model in models:
            offered.append(active_model)
            models[active_model]['label'] += ' · modelo ativo'
        allowed[key] = {'label': provider['label'], 'models': [models[model] for model in offered]}
    return allowed


def validated_config(values):
    if not isinstance(values, dict) or set(values) != set(DEFAULTS):
        raise ValueError('Configuração incompleta.')
    extras = values['extra_models']
    if not isinstance(extras, dict) or set(extras) - set(settings.PROVIDERS):
        raise ValueError('Catálogo de provedores inválido.')
    for models in extras.values():
        if (not isinstance(models, list) or len(models) > 50 or
                any(not isinstance(name, str) or not re.fullmatch(r'[a-zA-Z0-9][a-zA-Z0-9_./:-]{0,119}', name)
                    for name in models) or len(set(models)) != len(models)):
            raise ValueError('Identificador de modelo inválido no catálogo.')
    provider = values['llm_provider']
    if not isinstance(provider, str) or provider not in settings.PROVIDERS:
        raise ValueError('Selecione um provedor válido.')
    if values['llm_model'] not in [m['id'] for m in model_catalog(values)[provider]['models']]:
        raise ValueError('Selecione um modelo válido do provedor.')
    days = values['schedule_days']
    if (not isinstance(days, list) or not days or any(type(day) is not int or not 1 <= day <= 7 for day in days)
            or len(days) != len(set(days))):
        raise ValueError('Selecione dias da semana válidos.')
    if not isinstance(values['schedule_time'], str) or not re.fullmatch(r'(?:[01][0-9]|2[0-3]):[0-5][0-9]', values['schedule_time']):
        raise ValueError('Horário inválido. Use HH:MM.')
    try:
        ZoneInfo(values['schedule_timezone'])
    except (KeyError, ValueError, TypeError, ZoneInfoNotFoundError):
        raise ValueError('Fuso horário desconhecido.') from None
    if (type(values['radar_paused']) is not bool or type(values['radar_interval_hours']) is not int
            or values['radar_interval_hours'] not in (1, 2, 3, 4, 6, 8, 12, 24)
            or type(values['radar_daily_calls']) is not int or not 0 <= values['radar_daily_calls'] <= 3):
        raise ValueError('Intervalo ou orçamento do Radar inválido.')
    if type(values['schedule_paused']) is not bool:
        raise ValueError('Estado da agenda inválido.')
    if type(values['min_score']) is not int or not 0 <= values['min_score'] <= 10000:
        raise ValueError('A nota mínima deve estar entre 0 e 10000.')
    if type(values['max_posts']) is not int or not 1 <= values['max_posts'] <= 15:
        raise ValueError('A quantidade deve estar entre 1 e 15.')
    for channel, pattern in (
        ('telegram', r'(?:-?[1-9][0-9]{0,19}|@[a-zA-Z0-9_]{1,64})'),
        ('whatsapp', r'(?:\+?[0-9]{5,20}|[0-9-]{5,32}@(s\.whatsapp\.net|g\.us))'),
    ):
        value = values[channel + '_destination']
        if not isinstance(value, str) or (value and not re.fullmatch(pattern, value)):
            raise ValueError(f'Destino inválido para {channel}.')
    admin_ids = values['telegram_admin_ids']
    if admin_ids is not None and (not isinstance(admin_ids, list) or len(admin_ids) > 30 or
            any(not isinstance(item, str) or not re.fullmatch(r'[1-9][0-9]{0,19}', item) for item in admin_ids)
            or len(admin_ids) != len(set(admin_ids))):
        raise ValueError('IDs de administradores do Telegram inválidos.')
    for channel in CHANNELS:
        if type(values[channel + '_enabled']) is not bool:
            raise ValueError('Configuração de canais inválida.')
    if not any(values[channel + '_enabled'] for channel in CHANNELS):
        raise ValueError('Mantenha pelo menos um canal ativo.')
    editorial_config.validate(values)
    return dict(values)


def connection_flags(environ=None, *, config=None):
    env = effective_environment() if environ is None else environ
    return {
        **{key: bool(env.get(p['env_key'], '').strip()) for key, p in settings.PROVIDERS.items()},
        **{key: all(env.get(var, '').strip() for var in variables[:-1])
                and bool(delivery_destination(key, config, env)) for key, variables in CHANNELS.items()},
    }


def delivery_destination(channel, config=None, environ=None):
    env = effective_environment() if environ is None else environ
    return (config or {}).get(channel + '_destination') or env.get(CHANNELS[channel][-1], '').strip()


def delivery_enabled(channel, config):
    return config.get(channel + '_enabled', True)


def request_change(store, changes, *, actor, origin, expected_revision, request_id, restore_revision=None):
    if (not isinstance(changes, dict) or set(changes) - set(DEFAULTS) or
            type(expected_revision) is not int or expected_revision < 0):
        raise ValueError('Solicitação de configuração inválida.')
    if not isinstance(request_id, str) or not re.fullmatch(r'[A-Za-z0-9_.:-]{1,128}', request_id):
        raise ValueError('Identificador de solicitação inválido.')
    if not isinstance(actor, str) or not actor.strip() or len(actor) > 200:
        raise ValueError('Autor inválido.')
    if not isinstance(origin, str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,40}', origin):
        raise ValueError('Origem inválida.')
    if restore_revision is not None and (changes or type(restore_revision) is not int or restore_revision < 0):
        raise ValueError('Revisão de restauração inválida.')
    args = {'changes': changes, 'origin': origin, 'request_id': request_id,
            'expected_revision': expected_revision, 'restore_revision': restore_revision}
    identity = json.dumps([origin, actor, request_id], ensure_ascii=False)
    return store.enqueue('settings', actor, args, dedupe_key='settings:' + identity)


def radar_collection_due(policy, now):
    if policy.get("radar_paused", False):
        return False
    radar_time = now.astimezone(ZoneInfo("America/Sao_Paulo"))
    if radar_time.minute != 20 or radar_time.hour % policy.get("radar_interval_hours", 2):
        return False
    if policy.get("schedule_paused", False):
        return True
    zone = ZoneInfo(policy.get("schedule_timezone", "America/Sao_Paulo"))
    local = now.astimezone(zone)
    for offset in (-1, 0, 1):
        day = local.date() + timedelta(days=offset)
        if day.isoweekday() in policy.get("schedule_days", range(1, 8)):
            slot = datetime.combine(day, local_time.fromisoformat(policy.get("schedule_time", "08:00")), zone)
            delta = now.astimezone(timezone.utc) - slot.astimezone(timezone.utc)
            if -timedelta(hours=1) <= delta < timedelta(hours=2):
                return False
    return True



def next_radar_collection(config, now):
    if config.get('radar_paused'):
        return None
    local = now.astimezone(ZoneInfo('America/Sao_Paulo'))
    candidate = local.replace(minute=20, second=0, microsecond=0)
    if candidate <= local:
        candidate += timedelta(hours=1)
    for offset in range(24 * 8):
        slot = candidate + timedelta(hours=offset)
        if radar_collection_due(config, slot):
            return slot
    return None
