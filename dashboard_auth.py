"""Sessões locais à instância WSGI do painel administrativo."""
from collections import OrderedDict
from hmac import compare_digest
from html import escape
from http import HTTPStatus
from http.cookies import CookieError, SimpleCookie
import secrets
import threading
import time
from urllib.parse import parse_qs, urlencode

from dashboard_assets.views import HttpError

COOKIE = 'hn_admin_session'
LOGIN = '/admin/login'
LOGOUT = '/admin/logout'


class Sessions:
    def __init__(self, clock, ttl):
        self.clock = clock
        self.ttl = ttl
        self.entries = OrderedDict()
        self.lock = threading.Lock()

    def issue(self, authenticated):
        token = secrets.token_urlsafe(32)
        entry = (self.clock() + (self.ttl if authenticated else 300), authenticated,
                 secrets.token_urlsafe(32))
        with self.lock:
            self.entries[token] = entry
            while len(self.entries) > 1024:
                self.entries.popitem(last=False)
        return token, entry

    def get(self, token):
        with self.lock:
            entry = self.entries.get(token)
            if entry and entry[0] <= self.clock():
                del self.entries[token]
                return None
            return entry

    def discard(self, token):
        with self.lock:
            return self.entries.pop(token, None)


def _return_path(value):
    if (len(value) > 2048 or not value.startswith('/') or value.startswith('//')
            or '\\' in value or any(ord(char) < 32 or ord(char) > 126 for char in value)
            or value.split('?', 1)[0] in (LOGIN, LOGOUT)):
        return '/admin'
    return value


def protect(app, username, password, *, parse_form, check_origin, secure_cookie=None,
            clock=time.monotonic, ttl=8 * 3600):
    sessions = Sessions(clock, ttl)

    def protected(env, start_response):
        path, method = env['PATH_INFO'], env['REQUEST_METHOD']
        try:
            cookies = SimpleCookie(env.get('HTTP_COOKIE', ''))
            token = cookies[COOKIE].value if COOKIE in cookies else ''
        except CookieError:
            token = ''
        entry = sessions.get(token)
        secure = env.get('wsgi.url_scheme') == 'https' if secure_cookie is None else secure_cookie
        headers = [('Cache-Control', 'no-store'), ('Referrer-Policy', 'same-origin'),
                   ('X-Content-Type-Options', 'nosniff'), ('X-Frame-Options', 'DENY'),
                   ('Content-Security-Policy', "default-src 'none'; form-action 'self'; frame-ancestors 'none'; base-uri 'none'")]

        def respond(status, message='', location=None):
            body = message.encode('utf-8')
            if location:
                headers.append(('Location', location))
            headers.extend([('Content-Type', 'text/html; charset=utf-8'), ('Content-Length', str(len(body)))])
            start_response(f'{status} {HTTPStatus(status).phrase}', headers)
            return [] if method == 'HEAD' else [body]

        def cookie(value, age):
            attrs = f'; Path=/; Max-Age={age}; HttpOnly; SameSite=Lax'
            headers.append(('Set-Cookie', f'{COOKIE}={value}{attrs}' + ('; Secure' if secure else '')))

        try:
            if path == LOGIN:
                if method in ('GET', 'HEAD'):
                    if entry and entry[1]:
                        return respond(303, location='/admin')
                    token, entry = sessions.issue(False)
                    cookie(token, 300)
                    try:
                        target = parse_qs(env.get('QUERY_STRING', ''), max_num_fields=1).get('next', ['/admin'])[0]
                    except ValueError:
                        target = '/admin'
                    return respond(200, f'''<!doctype html><html lang="pt-BR"><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>Entrar · HN FastDigest</title>
<main><h1>Entrar no HN FastDigest</h1><form method="post" action="/admin/login">
<input type="hidden" name="csrf" value="{entry[2]}"><input type="hidden" name="next" value="{escape(_return_path(target), quote=True)}">
<p><label>Usuário <input name="username" autocomplete="username" required></label></p>
<p><label>Senha <input type="password" name="password" autocomplete="current-password" required></label></p>
<button>Entrar</button></form></main></html>''')
                if method != 'POST':
                    raise HttpError(405, 'Use o formulário de login.')
                check_origin(env)
                form = parse_form(env)
                if not entry or entry[1] or not compare_digest(form.get('csrf', '').encode(), entry[2].encode()):
                    raise HttpError(403, 'O formulário de login expirou.')
                if not (compare_digest(form.get('username', '').encode(), username.encode())
                        & compare_digest(form.get('password', '').encode(), password.encode())):
                    raise HttpError(401, 'Usuário ou senha inválidos.')
                if not sessions.discard(token):
                    raise HttpError(403, 'O formulário de login expirou.')
                new_token, _ = sessions.issue(True)
                cookie(new_token, ttl)
                return respond(303, location=_return_path(form.get('next', '/admin')))
            if not entry or not entry[1]:
                target = path + ('?' + env['QUERY_STRING'] if env.get('QUERY_STRING') else '')
                login = LOGIN + '?' + urlencode({'next': _return_path(target)})
                if method in ('GET', 'HEAD') and path == '/admin':
                    return respond(303, location=login)
                return respond(401, f'<p>Entre para continuar. <a href="{escape(login)}">Entrar no painel</a></p>')
            if path == LOGOUT:
                if method != 'POST':
                    raise HttpError(405, 'Use o botão Sair.')
                check_origin(env)
                form = parse_form(env)
                if not compare_digest(form.get('csrf', '').encode(), entry[2].encode()):
                    raise HttpError(403, 'Confirmação de saída inválida.')
                sessions.discard(token)
                cookie('', 0)
                return respond(303, location=LOGIN)
        except HttpError as error:
            return respond(error.status, f'<p>{escape(str(error))} <a href="{LOGIN}">Entrar no painel</a></p>')
        return app(env, start_response, entry[2])

    return protected
