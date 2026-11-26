"""Envio para WhatsApp via Evolution API, com conversão HTML->Markdown."""

import re
import time
from html import unescape

import requests

from credential_store import effective_environment


def html_to_whatsapp(text, *, shorten=True, budget_seconds=6):
    """Converte o HTML básico usado no Telegram para Markdown do WhatsApp,
    encurtando os links via is.gd. Sem flag DOTALL para espelhar o regex do JS."""
    if not text:
        return ''

    formatted = str(text)
    formatted = re.sub(r'<b>(.*?)</b>', r'*\1*', formatted)
    formatted = re.sub(r'<strong>(.*?)</strong>', r'*\1*', formatted)
    formatted = re.sub(r'<i>(.*?)</i>', r'_\1_', formatted)
    formatted = re.sub(r'<em>(.*?)</em>', r'_\1_', formatted)
    formatted = re.sub(r'<code>(.*?)</code>', r'```\1```', formatted)

    link_re = re.compile(r'<a\s+href="([^"]+)">(.*?)</a>')
    links = [
        {'full': m.group(0), 'url': m.group(1), 'label': m.group(2)}
        for m in link_re.finditer(formatted)
    ]

    deadline = time.monotonic() + budget_seconds
    shortened = {}
    for link in links:
        url = unescape(link["url"])
        remaining = deadline - time.monotonic()
        if url in shortened:
            formatted = formatted.replace(link["full"], f"{link['label']}: {shortened[url]}")
            continue
        if not shorten or remaining < 0.25:
            formatted = formatted.replace(link["full"], f"{link['label']}: {link['url']}")
            continue
        try:
            resp = requests.get(
                'https://is.gd/create.php',
                params={'format': 'simple', 'url': url},
                timeout=min(2, remaining),
                allow_redirects=False,
            )
            resp.raise_for_status()
            short_url = resp.text.strip()
            if not re.fullmatch(r"https://is\.gd/[A-Za-z0-9]+", short_url):
                short_url = link["url"]
            shortened[url] = short_url
            formatted = formatted.replace(link["full"], f"{link['label']}: {short_url}")
        except requests.RequestException:
            formatted = formatted.replace(link['full'], f"{link['label']}: {link['url']}")

    return unescape(re.sub(r'<[^>]*>', '', formatted))


class EvolutionError(RuntimeError):
    def __init__(self, message, *, uncertain=False):
        super().__init__(message)
        self.uncertain = uncertain


def check_connection(base, key, instance):
    try:
        state = requests.get(
            f'{base.rstrip("/")}/instance/connectionState/{instance}',
            headers={'apikey': key}, timeout=15, allow_redirects=False,
        )
        if not 200 <= state.status_code < 300:
            raise EvolutionError(f'Evolution API: HTTP {state.status_code} ao consultar conexão')
        connected = state.json().get('instance', {}).get('state') == 'open'
    except (requests.RequestException, ValueError, AttributeError):
        raise EvolutionError('Evolution API indisponível ao consultar conexão.') from None
    if not connected:
        raise EvolutionError('WhatsApp desconectado: reconecte a instância na Evolution API.')


def send_message(text, *, formatted=False, check=True, recipient=None):
    env = effective_environment()
    url_base = env.get('EVOLUTION_API_URL')
    api_key = env.get('EVOLUTION_API_KEY')
    instance = env.get('EVOLUTION_API_INSTANCE')
    number = recipient or env.get('WHATSAPP_NUMBER')  # Pode ser número ou JID de grupo

    if not (url_base and api_key and instance and number):
        print('⚠️ Evolution API não configurada corretamente no .env. Ignorando envio WhatsApp.')
        return None

    if check:
        check_connection(url_base, api_key, instance)
    url = f'{url_base.rstrip("/")}/message/sendText/{instance}'
    formatted_text = text if formatted else html_to_whatsapp(text)
    try:
        response = requests.post(
            url,
            json={'number': number, 'text': formatted_text, 'delay': 1200, 'linkPreview': False},
            headers={'apikey': api_key, 'Content-Type': 'application/json'},
            timeout=25, allow_redirects=False,
        )
        if not 200 <= response.status_code < 300:
            raise EvolutionError(f'Evolution API: HTTP {response.status_code}', uncertain=response.status_code >= 500)
        return response.json()
    except (requests.RequestException, ValueError):
        raise EvolutionError('Evolution API: resposta do envio indisponível.', uncertain=True) from None
