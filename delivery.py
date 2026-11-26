"""Renderização por canal e registro de cada parte antes do envio."""

import hashlib
import hmac
from html import escape
from html.parser import HTMLParser
import json

import requests

from credential_store import effective_environment
import evolution
import telegram
from runtime_config import CHANNELS, connection_flags, delivery_destination, delivery_enabled

CHANNEL_LABEL = {'telegram': 'Telegram', 'whatsapp': 'WhatsApp'}
TELEGRAM_LIMIT = 3900


def destinations(config, environ=None):
    """Public host projection. Tokens key the recipient hashes and stay on the host."""
    env = effective_environment() if environ is None else environ
    flags = connection_flags(env, config=config)
    channels = {}
    digests = {}
    for channel in CHANNELS:
        if not delivery_enabled(channel, config) or not flags[channel]:
            continue
        recipient = delivery_destination(channel, config, env)
        # For a group JID, the suffix after @ describes the domain instead of the recipient.
        account = recipient.split('@', 1)[0] or recipient.lstrip('@')
        visible = account[-4:] if len(account) > 4 else ''
        channels[channel] = '••••' + visible
        if channel == 'telegram':
            secret = env['TELEGRAM_BOT_TOKEN']
            route = [channel, recipient]
        else:
            secret = env['EVOLUTION_API_KEY']
            route = [channel, env['EVOLUTION_API_URL'].rstrip('/'), env['EVOLUTION_API_INSTANCE'], recipient]
        digests[channel] = hmac.new(secret.encode(), json.dumps(route).encode(), 'sha256').hexdigest()
    fingerprint = hashlib.sha256(json.dumps(digests, sort_keys=True).encode()).hexdigest()[:24]
    return {'channels': channels, 'fingerprint': fingerprint}


class TelegramText(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.text = []

    def handle_data(self, data):
        self.text.append(data)

    def handle_starttag(self, tag, attrs):
        if tag == 'a':
            href = dict(attrs).get('href', '')
            if href.startswith(('http://', 'https://')):
                self.text.append(href + ' ')


def render_telegram(full_message):
    """Usa o formato atual; partes fora do limite usam texto e links completos."""
    from hn_summary import chunk_telegram_message

    chunks = []
    for chunk in chunk_telegram_message(full_message):
        if len(chunk.encode('utf-16-le')) // 2 <= TELEGRAM_LIMIT:
            chunks.append(chunk)
            continue
        parser = TelegramText()
        parser.feed(chunk)
        parser.close()
        plain = ''.join(parser.text)
        if plain.strip():
            # Cada caractere, mesmo após escape HTML, ocupa no máximo 5 posições.
            chunks.extend(escape(plain[i:i + 700], quote=False) for i in range(0, len(plain), 700))
    return chunks


def render_edition(content, *, shorten=False):
    from hn_summary import POST_SEPARATOR, build_grouped_message

    html = build_grouped_message(content['intro'], content['novelty'], content['items'], content.get('presentation'))
    return {
        'telegram': render_telegram(html),
        'whatsapp': [evolution.html_to_whatsapp(html.replace(POST_SEPARATOR, '').strip(), shorten=shorten)],
    }


def _whatsapp_connection():
    env = effective_environment()
    evolution.check_connection(
        env['EVOLUTION_API_URL'], env['EVOLUTION_API_KEY'], env['EVOLUTION_API_INSTANCE'],
    )


def _send(channel, payload, *, recipient=None):
    env = effective_environment()
    if channel == 'telegram':
        response = telegram.send_message(
            env['TELEGRAM_BOT_TOKEN'], recipient or env['TELEGRAM_CHAT_ID'], payload, safe_send=True,
        )
        return (response.get('result') or {}).get('message_id')
    response = evolution.send_message(payload, formatted=True, check=False, recipient=recipient)
    return ((response or {}).get('key') or {}).get('id')


def test_integration(target, config, *, send=False):
    if send and target not in CHANNELS:
        raise ValueError('Selecione um canal de entrega.')
    provider = config['llm_provider']
    if not connection_flags(config=config).get(provider if target == 'llm' else target):
        raise ValueError('Integração sem credencial ou destino configurado.')
    try:
        if target == 'whatsapp':
            _whatsapp_connection()
        elif target == 'telegram' and not send:
            telegram._api(effective_environment()['TELEGRAM_BOT_TOKEN'], 'getChat',
                          {'chat_id': delivery_destination(target, config)})
        elif target == 'llm':
            from llm import call_llm_json

            result = call_llm_json('Retorne {"ok": true}.', {
                'type': 'object', 'properties': {'ok': {'type': 'boolean'}}, 'required': ['ok'],
            }, retries=1, provider=provider, model=config['llm_model'])
            if not isinstance(result, dict) or result.get('ok') is not True:
                raise ValueError('Resposta de verificação inválida.')
        if send:
            if not delivery_enabled(target, config):
                raise ValueError('Canal desabilitado.')
            _send(target, 'HN FastDigest · Mensagem de teste administrativo.',
                  recipient=delivery_destination(target, config))
    except Exception:
        raise ValueError('Sem confirmação da integração. Confira a credencial, o destino e o provedor.') from None


def _error_status(channel, error):
    if isinstance(error, evolution.EvolutionError):
        return ('uncertain' if error.uncertain else 'failed'), str(error)
    if isinstance(error, requests.HTTPError) and error.response is not None:
        status = error.response.status_code
        return ('uncertain' if status >= 500 else 'failed'), f'{CHANNEL_LABEL[channel]}: HTTP {status}'
    return 'uncertain', f'{CHANNEL_LABEL[channel]}: resultado do envio indisponível.'


def send_edition(store, edition, config, *, retry_channel=None):
    edition_id = edition['id']
    configured = connection_flags(config=config)
    rows = store.list_deliveries(edition_id)
    if retry_channel:
        selected = [retry_channel]
        if not any(row['channel'] == retry_channel and row['status'] in ('pending', 'failed') for row in rows):
            raise ValueError('O canal não tem partes elegíveis para nova tentativa.')
    else:
        selected = [channel for channel in CHANNELS if delivery_enabled(channel, config) and configured[channel]]
        if not selected:
            return 'failed', 'Nenhum canal ativo e configurado.'
        rendered = edition['content'].get('preview') or render_edition(edition['content'])
        store.prepare_deliveries(edition_id, [
            (channel, index, part)
            for channel in selected
            for index, part in enumerate(rendered[channel], 1)
        ])
        rows = store.list_deliveries(edition_id)

    for channel in selected:
        parts = [row for row in rows if row['channel'] == channel]
        if not (configured[channel] and delivery_enabled(channel, config)):
            continue
        if any(row['status'] in ('sending', 'uncertain') for row in parts):
            continue
        waiting = [row for row in parts if row['status'] in ('pending', 'failed')]
        if not waiting:
            continue
        if channel == 'whatsapp':
            try:
                _whatsapp_connection()
            except evolution.EvolutionError as error:
                for row in waiting:
                    store.set_delivery(edition_id, channel, row['part'], 'failed', error=str(error))
                continue
        for row in waiting:
            part = row['part']
            store.set_delivery(edition_id, channel, part, 'sending')
            try:
                recipient = config.get(channel + '_destination')
                remote_id = (_send(channel, row['payload'], recipient=recipient) if recipient
                             else _send(channel, row['payload']))
            except (evolution.EvolutionError, requests.RequestException, RuntimeError, ValueError, AttributeError) as error:
                status, reason = _error_status(channel, error)
                store.set_delivery(edition_id, channel, part, status, error=reason)
                if status == 'uncertain':
                    break
            else:
                store.set_delivery(edition_id, channel, part, 'accepted', remote_id=remote_id)

    statuses = [row['status'] for row in store.list_deliveries(edition_id)]
    if statuses and all(status == 'accepted' for status in statuses):
        return 'completed', None
    if 'accepted' in statuses:
        return 'partial', 'Uma ou mais partes não foram confirmadas.'
    if 'uncertain' in statuses:
        return 'uncertain', 'O resultado de um envio não pôde ser confirmado.'
    return 'failed', 'Nenhum canal confirmou a entrega.'
