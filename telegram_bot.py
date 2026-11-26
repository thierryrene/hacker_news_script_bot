"""Bot Telegram com polling — responde /menu e callbacks de configuração."""

import time

from dotenv import load_dotenv
from requests.exceptions import HTTPError

from credential_store import effective_environment
import telegram


def run_polling():
    load_dotenv(override=False)
    token = None

    # O menu importa módulos que leem os caminhos de dados na inicialização.
    import telegram_menu

    print('🤖 Bot Telegram iniciado. Aguardando /menu …')
    offset = None

    while True:
        try:
            configured_token = effective_environment().get('TELEGRAM_BOT_TOKEN', '').strip()
            if not configured_token:
                time.sleep(5)
                continue
            if configured_token != token:
                token, offset = configured_token, None
            try:
                telegram_menu.notify_finished_jobs(token)
            except Exception as err:
                print(f'⚠️ Erro ao consultar resultados ({type(err).__name__}).')

            resp = telegram.get_updates(token, offset=offset, timeout=10)
            for update in resp.get('result', []):
                offset = update['update_id'] + 1
                if 'callback_query' in update:
                    telegram_menu.handle_callback(token, update['callback_query'])
                elif 'message' in update:
                    telegram_menu.handle_message(token, update['message'])
        except KeyboardInterrupt:
            print('\n👋 Bot encerrado.')
            break
        except HTTPError as err:
            status = err.response.status_code if err.response is not None else None
            if status == 409:
                print('⚠️ Conflito HTTP 409 do Telegram. Verifique se há outro receptor ou webhook.')
            else:
                print(f'⚠️ Erro HTTP do Telegram ({status or "sem código"}).')
            time.sleep(3)
        except Exception as err:
            print(f'⚠️ Erro no polling ({type(err).__name__}).')
            time.sleep(3)


if __name__ == '__main__':
    run_polling()
