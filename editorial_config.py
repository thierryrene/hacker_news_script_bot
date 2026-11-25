"""Preferências editoriais do digest, compartilhadas pelo host e pelo painel."""

import math
import os
from string import Formatter


DEFAULTS = {
    'prompt_intro': 'Escreva a abertura de um digest diário do Hacker News em português em 1-2 frases '
                    'sobre os temas dominantes e destaques do dia. Seja direto e informativo, sem hashtags.',
    'prompt_post': 'Para cada notícia, gere um único emoji, TL;DR em português e 1-3 tags curtas. '
                   'Devolva um item para cada post com o mesmo ID.',
    'prompt_comment': 'Para cada post, resuma a voz da comunidade em português em 1-2 frases sem HTML '
                      'e classifique o tom. Devolva um item para cada post com o mesmo ID.',
    'header_template': '📰 HACKER NEWS - TOP STORIES 🚀',
    'section_template': '{emoji} {tag}',
    'show_intro': True,
    'show_novelty': True,
    'show_sections': True,
    'comment_limit': 5,
    'comment_chars': 400,
    'excerpt_chars': 1500,
    'cache_ttl_days': 7,
    'comment_refresh_growth': 0.25,
}
PRESENTATION = ('header_template', 'section_template', 'show_intro', 'show_novelty', 'show_sections')


def host_defaults():
    values = DEFAULTS.copy()
    try:
        values['cache_ttl_days'] = max(0, int(os.environ.get('CACHE_TTL_DAYS', '7')))
    except ValueError:
        pass
    try:
        growth = float(os.environ.get('COMMENT_REFRESH_GROWTH', '0.25'))
        if math.isfinite(growth):
            values['comment_refresh_growth'] = max(0.0, growth)
    except ValueError:
        pass
    return values


def _validate_template(template, maximum, allowed):
    if not isinstance(template, str) or not template.strip() or len(template) > maximum:
        raise ValueError(f'O template deve ter entre 1 e {maximum} caracteres.')
    try:
        for _, name, spec, conversion in Formatter().parse(template):
            if name is not None and (name not in allowed or spec or conversion):
                raise ValueError
    except ValueError:
        raise ValueError('Template inválido. Variáveis aceitas: ' + ', '.join(sorted(allowed))) from None


def validate(values):
    for name in ('prompt_intro', 'prompt_post', 'prompt_comment'):
        value = values[name]
        if not isinstance(value, str) or not value.strip() or len(value) > 2000:
            raise ValueError('As instruções editoriais devem ter entre 1 e 2000 caracteres.')
    _validate_template(values['header_template'], 160, {'count'})
    _validate_template(values['section_template'], 100, {'emoji', 'tag'})
    if any(type(values[name]) is not bool for name in ('show_intro', 'show_novelty', 'show_sections')):
        raise ValueError('Seleção de seções inválida.')
    for name, lower, upper in (('comment_limit', 0, 5), ('comment_chars', 1, 400), ('excerpt_chars', 1, 1500)):
        if type(values[name]) is not int or not lower <= values[name] <= upper:
            raise ValueError(f'Valor inválido de {name}. Use um inteiro entre {lower} e {upper}.')
    if type(values['cache_ttl_days']) is not int or values['cache_ttl_days'] < 0:
        raise ValueError('Validade do cache deve ser um inteiro não negativo.')
    growth = values['comment_refresh_growth']
    if type(growth) not in (int, float) or not 0 <= growth or (type(growth) is float and not math.isfinite(growth)):
        raise ValueError('O crescimento de comentários deve ser um número finito não negativo.')


def example(config):
    """Amostra determinística para comparar antes de salvar. Não chama provedores."""
    values = {**DEFAULTS, **config}
    validate(values)
    lines = [values['header_template'].format(count=1)]
    if values['show_intro']:
        lines.append('Hoje, pesquisadores apresentam um novo telescópio.')
    if values['show_novelty']:
        lines.append('🆕 1 novos · 🔄 0 ainda no top')
    if values['show_sections']:
        lines.append(values['section_template'].format(emoji='🔬', tag='Ciência'))
    lines.extend(['Primeira luz do telescópio', 'TL;DR: as primeiras imagens revelam novas galáxias.'])
    if values['comment_limit']:
        lines.append('Comunidade: leitores comentam a resolução das imagens.')
    lines.extend(['', 'Instrução de abertura: ' + values['prompt_intro'],
                  'Instrução para notícias: ' + values['prompt_post'],
                  'Instrução para comentários: ' + values['prompt_comment']])
    return '\n'.join(lines)
