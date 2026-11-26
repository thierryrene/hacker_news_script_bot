"""Construção e handlers do menu /menu do bot Telegram."""

from datetime import datetime, timedelta, timezone
import hashlib
import hmac
from html import escape
import os
import sqlite3

from requests import RequestException

import telegram
from delivery import CHANNEL_LABEL, destinations
from operations import Store
from runtime_config import connection_flags, model_catalog, request_change, snapshot


def _btn(text, callback_data):
    return {'text': text, 'callback_data': callback_data}


def _keyboard(rows):
    return {'inline_keyboard': rows}


def _state():
    return snapshot(Store(readonly=True))


def _labels(config):
    provider = model_catalog(config)[config['llm_provider']]
    model = next((m['label'] for m in provider['models'] if m['id'] == config['llm_model']), config['llm_model'])
    return escape(provider['label']), escape(model)


def main_menu_markup():
    return _keyboard([
        [_btn('🤖 Modelo de resumo', 'n:model')],
        [_btn('📋 Ver configuração', 'n:status')],
        [_btn('🚀 Enviar digest agora', 'a:run')],
    ])


def providers_markup():
    rows = []
    for provider_id, provider in model_catalog(_state()['config']).items():
        rows.append([_btn(
            provider['label'],
            f'n:p:{provider_id}',
        )])
    rows.append([_btn('« Voltar', 'n:main')])
    return _keyboard(rows)


def _model_key(provider, model):
    # Telegram limits callback_data to 64 bytes, including the displayed revision.
    return hashlib.sha256(f'{provider}/{model}'.encode()).hexdigest()[:20]


def models_markup(provider_id):
    state = _state()
    current = state['config']
    provider = model_catalog(current).get(provider_id)
    if not provider:
        return main_menu_markup()
    rows = []
    for model in provider['models']:
        prefix = '✅ ' if (
            current['llm_provider'] == provider_id and current['llm_model'] == model['id']
        ) else ''
        rows.append([_btn(
            f'{prefix}{model["label"]}',
            f's:{state["revision"]}:{_model_key(provider_id, model["id"])}',
        )])
    rows.append([_btn('« Provedores', 'n:model'), _btn('« Menu', 'n:main')])
    return _keyboard(rows)


def main_menu_text():
    provider_label, model_label = _labels(_state()['config'])
    return (
        '<b>⚙️ Configurações — HN FastDigest</b>\n\n'
        f'Modelo atual: <b>{provider_label}</b>\n'
        f'↳ <code>{model_label}</code>\n\n'
        'Escolha uma opção abaixo:'
    )


def providers_text():
    return (
        '<b>🤖 Modelo de resumo</b>\n\n'
        'Selecione o provedor de IA.\n'
        'O worker verifica a credencial ao aplicar a mudança.'
    )


def models_text(provider_id):
    provider = model_catalog(_state()['config']).get(provider_id)
    if not provider:
        return main_menu_text()
    return (
        f"<b>{escape(provider['label'])}</b>\n\n"
        'Escolha o modelo para os resumos:'
    )


def status_text():
    store = Store(readonly=True)
    state = snapshot(store)
    cfg = state['config']
    provider_label, model_label = _labels(cfg)
    ok = connection_flags().get(cfg['llm_provider'])
    days = ('seg', 'ter', 'qua', 'qui', 'sex', 'sáb', 'dom')
    schedule = ', '.join(days[d - 1] for d in cfg['schedule_days'])
    channels = ', '.join(label for key, label in [('telegram', 'Telegram'), ('whatsapp', 'WhatsApp')]
                         if cfg[key + '_enabled'])
    lines = [
        f'<b>📋 Configuração · revisão {state["revision"]}</b>',
        f'Provedor: {provider_label}',
        f'Modelo: <code>{escape(cfg["llm_model"])}</code> ({model_label})',
        'Credencial: ' + ('presente' if ok else 'ausente'),
        f'Nota mínima: {cfg["min_score"]} · Máximo de posts: {cfg["max_posts"]}',
        f'Canais ativos: {channels}',
        f'Agenda: {schedule}, {cfg["schedule_time"]} ({escape(cfg["schedule_timezone"])})'
        + (' · pausada' if cfg['schedule_paused'] else ''),
    ]
    observed = store.worker_state()
    if observed and observed.get('seen_at'):
        last = datetime.fromisoformat(observed['seen_at'])
        if datetime.now(timezone.utc) - last > timedelta(minutes=5):
            lines.append('Worker sem sinal recente desde ' + escape(last.isoformat()) + '.')
    else:
        lines.append('Worker ainda sem sinal registrado.')
    if not state['initialized']:
        lines.append('Aguardando a configuração inicial do worker.')
    return '\n'.join(lines)


def _settings_result(store, job_id):
    job = store.get_settings_job(job_id)
    if not job:
        return 'Solicitação não encontrada.'
    if job['status'] == 'completed':
        revision = (job.get('result') or {}).get('revision')
        return f'Solicitação #{job_id} aplicada' + (f' na revisão {revision}.' if revision else '.')
    if job['status'] == 'queued':
        return f'Solicitação #{job_id} na fila. Aguardando o worker. A configuração continua na revisão aplicada.'
    if job['status'] == 'running':
        return f'O worker está processando a solicitação #{job_id}.'
    return f'Solicitação #{job_id} rejeitada. {escape(job.get("error") or "Consulte o histórico.")}'


def _show_settings_result(token, chat_id, message_id, job_id):
    telegram.edit_message(
        token, chat_id, message_id, _settings_result(Store(readonly=True), job_id),
        reply_markup=_keyboard([
            [_btn('Consultar resultado', f'n:job:{job_id}')],
            [_btn('Recarregar modelos', 'n:model'), _btn('Ver configuração', 'n:status')],
        ]),
    )


def is_authorized(chat_id, user_id):
    allowed_chat = os.environ.get('TELEGRAM_CHAT_ID', '').strip()
    configured = _state()['config'].get('telegram_admin_ids')
    if configured is not None:
        return str(user_id) in configured
    admin_ids = {
        item.strip()
        for item in os.environ.get('TELEGRAM_ADMIN_IDS', '').split(',')
        if item.strip()
    }
    if allowed_chat and not allowed_chat.startswith(('-', '@')) and str(chat_id) == allowed_chat:
        return True
    if admin_ids and str(user_id) in admin_ids:
        return True
    return False


def _confirmation(token, chat_id, message_id, user_id, nonce, fingerprint):
    scope = f'{chat_id}/{message_id}/{user_id}/{nonce}/{fingerprint}'
    signature = hmac.new(token.encode(), scope.encode(), 'sha256').hexdigest()[:18]
    return f'a:c:{nonce}:{fingerprint}:{signature}'


def _show_destinations(token, chat_id, message_id, user_id, callback_id, plan):
    channels = plan['channels']
    if not channels:
        telegram.answer_callback(token, callback_id, 'Nenhum canal ativo com destino e credencial.', show_alert=True)
        return
    lines = ['<b>Confirmar envio imediato</b>', 'O digest será gerado e enviado para:']
    lines.extend(f'{CHANNEL_LABEL[channel]} · {escape(mask)}' for channel, mask in channels.items())
    nonce = hashlib.sha256(callback_id.encode()).hexdigest()[:14]
    confirm = _confirmation(token, chat_id, message_id, user_id, nonce, plan['fingerprint'])
    telegram.edit_message(token, chat_id, message_id, '\n'.join(lines),
                          reply_markup=_keyboard([[_btn('Confirmar envio', confirm)], [_btn('Voltar', 'n:main')]]))
    telegram.answer_callback(token, callback_id)


def send_menu(token, chat_id):
    return telegram.send_message(
        token,
        chat_id,
        main_menu_text(),
        reply_markup=main_menu_markup(),
    )


def handle_callback(token, callback_query):
    data = callback_query.get('data') or ''
    message = callback_query.get('message') or {}
    chat_id = message.get('chat', {}).get('id')
    message_id = message.get('message_id')
    user_id = callback_query.get('from', {}).get('id')
    callback_id = callback_query.get('id')

    if not is_authorized(chat_id, user_id):
        telegram.answer_callback(token, callback_id, 'Sem permissão.', show_alert=True)
        return

    if data == 'n:main':
        telegram.edit_message(token, chat_id, message_id, main_menu_text(), reply_markup=main_menu_markup())
        telegram.answer_callback(token, callback_id)
        return

    if data == 'n:model':
        telegram.edit_message(token, chat_id, message_id, providers_text(), reply_markup=providers_markup())
        telegram.answer_callback(token, callback_id)
        return

    if data == 'n:status':
        telegram.edit_message(
            token, chat_id, message_id, status_text(),
            reply_markup=_keyboard([[ _btn('« Menu', 'n:main') ]]),
        )
        telegram.answer_callback(token, callback_id)
        return

    if data.startswith('n:p:'):
        provider_id = data.split(':', 2)[2]
        telegram.edit_message(
            token, chat_id, message_id, models_text(provider_id),
            reply_markup=models_markup(provider_id),
        )
        telegram.answer_callback(token, callback_id)
        return

    if data.startswith('n:job:') and data[6:].isascii() and data[6:].isdigit():
        _show_settings_result(token, chat_id, message_id, int(data[6:]))
        telegram.answer_callback(token, callback_id)
        return

    if data.startswith('s:'):
        try:
            _, revision, key = data.split(':')
            if not revision.isascii() or not revision.isdigit():
                raise ValueError('Menu antigo. Reabra /menu para escolher o modelo.')
            catalog = model_catalog(_state()['config'])
            selected = next(((pid, model['id']) for pid, provider in catalog.items()
                             for model in provider['models'] if _model_key(pid, model['id']) == key), None)
            if not selected:
                raise ValueError('Modelo indisponível. Recarregue o menu.')
            provider_id, model_id = selected
            job_id = request_change(
                Store(), {'llm_provider': provider_id, 'llm_model': model_id},
                actor=f'telegram:{user_id}', origin='telegram', expected_revision=int(revision),
                request_id=f'telegram-{callback_id}',
            )
        except ValueError as err:
            telegram.answer_callback(token, callback_id, str(err), show_alert=True)
            return
        except (OSError, sqlite3.Error):
            telegram.answer_callback(token, callback_id, 'Fila indisponível. Reabra /menu.', show_alert=True)
            return
        _show_settings_result(token, chat_id, message_id, job_id)
        telegram.answer_callback(token, callback_id, f'Solicitação #{job_id} registrada.')
        return

    if data == 'a:run':
        _show_destinations(token, chat_id, message_id, user_id, callback_id, destinations(_state()['config']))
        return

    if data.startswith('a:c:'):
        parts = data.split(':')
        if len(parts) != 5 or not data.isascii():
            telegram.answer_callback(token, callback_id, 'Confirmação inválida.', show_alert=True)
            return
        _, _, nonce, fingerprint, _ = parts
        expected = _confirmation(token, chat_id, message_id, user_id, nonce, fingerprint)
        if not hmac.compare_digest(expected, data):
            telegram.answer_callback(token, callback_id, 'Abra o envio pelo seu menu para confirmar.', show_alert=True)
            return
        if fingerprint != destinations(_state()['config'])['fingerprint']:
            telegram.answer_callback(token, callback_id, 'Destinos alterados. Reabra /menu e confirme.', show_alert=True)
            return
        try:
            # Repeated clicks on the same confirmation keep one durable request id.
            job_id, created = Store().enqueue_telegram_digest(
                chat_id, user_id, f'confirm:{chat_id}:{user_id}:{nonce}', fingerprint=fingerprint,
            )
        except (OSError, sqlite3.Error) as error:
            print(f'Não foi possível registrar o digest solicitado pelo Telegram ({type(error).__name__}).')
            telegram.answer_callback(token, callback_id, 'Não foi possível registrar a solicitação.', show_alert=True)
            return
        if created:
            telegram.answer_callback(token, callback_id, f'Digest #{job_id} registrado na fila.')
        else:
            telegram.answer_callback(token, callback_id, f'O digest #{job_id} já foi solicitado.', show_alert=True)
        return

    telegram.answer_callback(token, callback_id)


def handle_message(token, message):
    text = (message.get('text') or '').strip()
    chat_id = message.get('chat', {}).get('id')
    user_id = message.get('from', {}).get('id')

    if text.split('@')[0].lower() not in ('/menu', '/start', '/config'):
        return

    if not is_authorized(chat_id, user_id):
        telegram.send_message(token, chat_id, '⛔ Você não tem permissão para usar este bot.')
        return

    if text.split('@')[0].lower() == '/start':
        telegram.send_message(
            token,
            chat_id,
            '👋 <b>HN FastDigest</b>\n\nUse /menu para ajustar modelo e configurações.',
        )
        return

    send_menu(token, chat_id)


_DIGEST_RESULTS = {
    'completed': '✅ Resumo enviado.',
    'degraded': '⚠️ Resumo enviado com conteúdo incompleto.',
    'empty': 'Nenhum post atingiu a nota mínima.',
    'partial': '⚠️ Envio parcial. Consulte o painel para ver os canais confirmados.',
    'unavailable': '❌ Não foi possível consultar o Hacker News.',
    'uncertain': '⚠️ Resultado do envio não confirmado. Consulte o painel antes de reenviar.',
}


def notify_finished_jobs(token):
    store = Store()
    job = store.next_telegram_notification()
    if not job:
        return

    status = (job['result'] or {}).get('status', job['status'])
    text = _DIGEST_RESULTS.get(status, '❌ Falha ao executar o resumo. Consulte o painel para ver os detalhes.')
    retry_after = None
    try:
        telegram.send_message(token, job['chat_id'], f'Solicitação #{job["id"]}\n{text}',
                              parse_mode=None, safe_send=True)
    except (RequestException, RuntimeError) as error:
        response = getattr(error, 'response', None)
        status_code = response.status_code if response is not None else None
        permanent = status_code is not None and 400 <= status_code < 500 and status_code != 429
        if not permanent and job['attempts'] < 4:
            retry_after = 30 * 2 ** job['attempts']
        print(f'Falha ao notificar solicitação #{job["id"]} pelo Telegram ({type(error).__name__}).')
    store.finish_telegram_notification(job['id'], retry_after=retry_after)
