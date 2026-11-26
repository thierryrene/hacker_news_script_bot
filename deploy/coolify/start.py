"""Painel atrás do proxy HTTPS. A fila e as projeções são compartilhadas com o host."""

from wsgiref.simple_server import make_server

from dotenv import dotenv_values
from dashboard import QuietRequestHandler, create_app
from dashboard_backend import DashboardBackend
from newsletter_studio import Studio


def application(credentials, state='/state'):
    actions = credentials.get('HN_DASHBOARD_ACTIONS') == '1'
    backend = DashboardBackend(path=f'{state}/operations.db', allow_settings=True,
                               allow_preview=True, allow_actions=actions,
                               radar_directory=f'{state}/radar')
    return create_app(backend, username=credentials['HN_DASHBOARD_USER'],
                      password=credentials['HN_DASHBOARD_PASSWORD'], secure_cookie=True,
                      allow_actions=actions, allow_settings=True, allow_preview=True,
                      credential_socket=credentials.get('HN_CREDENTIAL_SOCKET'),
                      newsletter=Studio(f'{state}/newsletter/studio.db'))


if __name__ == '__main__':
    app = application(dotenv_values('/run/hn-dashboard.env'))
    with make_server('0.0.0.0', 8796, app, handler_class=QuietRequestHandler) as server:
        server.serve_forever()
