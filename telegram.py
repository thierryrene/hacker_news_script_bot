"""Wrapper da API do Telegram (Bot API)."""

import requests
import time


def _api(token, method, payload=None, *, safe_send=False):
    url = f'https://api.telegram.org/bot{token}/{method}'
    retriable = (429,) if safe_send else (429, 500, 502, 503, 504)
    for attempt in range(4):
        timeout = max(5, (payload or {}).get('timeout', 0) + 5) if method == 'getUpdates' else 30
        resp = requests.post(url, json=payload or {}, timeout=timeout, allow_redirects=False)
        if resp.status_code in retriable and attempt < 3:
            delay = 2 ** (attempt + 1)
            if resp.status_code == 429:
                try:
                    delay = float(resp.json().get('parameters', {}).get('retry_after', delay))
                except (AttributeError, TypeError, ValueError):
                    pass
            time.sleep(min(max(float(delay), 1), 120))
            continue
        resp.raise_for_status()
        result = resp.json()
        if not result.get('ok'):
            raise RuntimeError('Telegram: resposta sem confirmação do envio.')
        return result


def send_message(token, chat_id, text, parse_mode='HTML', disable_web_page_preview=True, reply_markup=None, *, safe_send=False):
    payload = {
        'chat_id': chat_id,
        'text': text,
        'parse_mode': parse_mode,
        'disable_web_page_preview': disable_web_page_preview,
    }
    if reply_markup is not None:
        payload['reply_markup'] = reply_markup
    post_options = {'safe_send': True} if safe_send else {}
    return _api(token, 'sendMessage', payload, **post_options)


def edit_message(token, chat_id, message_id, text, parse_mode='HTML', reply_markup=None):
    payload = {
        'chat_id': chat_id,
        'message_id': message_id,
        'text': text,
        'parse_mode': parse_mode,
    }
    if reply_markup is not None:
        payload['reply_markup'] = reply_markup
    return _api(token, 'editMessageText', payload)


def answer_callback(token, callback_query_id, text=None, show_alert=False):
    payload = {'callback_query_id': callback_query_id, 'show_alert': show_alert}
    if text:
        payload['text'] = text
    return _api(token, 'answerCallbackQuery', payload)


def get_updates(token, offset=None, timeout=30):
    payload = {'timeout': timeout, 'allowed_updates': ['message', 'callback_query']}
    if offset is not None:
        payload['offset'] = offset
    return _api(token, 'getUpdates', payload)
