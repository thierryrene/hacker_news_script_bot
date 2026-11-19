"""Configuração compartilhada pelo agendamento, bot e painel."""

import json
import os

import settings

CHANNELS = {
    'telegram': ('TELEGRAM_BOT_TOKEN', 'TELEGRAM_CHAT_ID'),
    'whatsapp': ('EVOLUTION_API_URL', 'EVOLUTION_API_KEY', 'EVOLUTION_API_INSTANCE', 'WHATSAPP_NUMBER'),
}
DEFAULTS = {
    **settings.DEFAULTS,
    'min_score': 50,
    'max_posts': 15,
    'telegram_enabled': True,
    'whatsapp_enabled': True,
}


def configuration(store, *, defaults=None):
    legacy = {}
    try:
        with open(settings.SETTINGS_PATH, encoding='utf-8') as file:
            legacy = json.load(file)
    except (OSError, ValueError):
        pass
    legacy = {key: legacy[key] for key in settings.DEFAULTS if isinstance(legacy, dict) and key in legacy}
    legacy = settings._merge_defaults(legacy) if legacy else {}
    return {**DEFAULTS, **(defaults or {}), **legacy, **(store.get_config() or {})}


def validated_config(values):
    if set(values) != set(DEFAULTS):
        raise ValueError('Configuração incompleta.')
    provider = settings.PROVIDERS.get(values['llm_provider'])
    if provider is None or values['llm_model'] not in {m['id'] for m in provider['models']}:
        raise ValueError('Selecione um modelo válido do provedor.')
    if type(values['min_score']) is not int or not 0 <= values['min_score'] <= 10000:
        raise ValueError('A nota mínima deve estar entre 0 e 10000.')
    if type(values['max_posts']) is not int or not 1 <= values['max_posts'] <= 15:
        raise ValueError('A quantidade deve estar entre 1 e 15.')
    for channel in CHANNELS:
        if type(values[channel + '_enabled']) is not bool:
            raise ValueError('Configuração de canais inválida.')
    if not any(values[channel + '_enabled'] for channel in CHANNELS):
        raise ValueError('Mantenha pelo menos um canal ativo.')
    return dict(values)


def connection_flags(environ=None):
    env = os.environ if environ is None else environ
    return {
        **{key: bool(env.get(p['env_key'], '').strip()) for key, p in settings.PROVIDERS.items()},
        **{key: all(env.get(var, '').strip() for var in variables) for key, variables in CHANNELS.items()},
    }


def delivery_enabled(channel, config):
    return config.get(channel + '_enabled', True)
