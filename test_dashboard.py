import base64
import hashlib
import re
import unittest
from io import BytesIO
from html import unescape
from urllib.parse import urlencode
from wsgiref.util import setup_testing_defaults
from wsgiref.validate import validator

from dashboard import create_app


class FakeBackend:
    def __init__(self):
        self.calls = []
        self.jobs = []
        self.edition = {
            'id': 7, 'status': 'draft', 'created_at': '2026-11-19T12:00:00+00:00',
            'content': {
                'intro': '<script>injetado</script>',
                'items': [{
                    'post': {'id': 27, 'title': '<Notícia>', 'url': 'javascript:alert(1)'},
                    'summary': {'tldr': 'Resumo editorial', 'tags': ['Python']},
                    'comment': {'summary': 'Comentário editorial', 'tone': 'neutro'},
                }],
            },
            'deliveries': [
                {'channel': 'telegram', 'status': 'failed', 'part': 1,
                 'attempts': 1, 'error': 'SEGREDO', 'remote_id': 'SEGREDO'},
                {'channel': 'whatsapp', 'status': 'pending', 'part': 1},
                {'channel': 'whatsapp', 'status': 'uncertain', 'part': 2},
            ],
        }

    def overview(self):
        return {'latest_run': {'status': 'unavailable', 'error': 'SEGREDO',
                               'stats': {'cache': {'post_hits': 6}}},
                'latest_edition': self.edition,
                'next_run': '2026-11-20T11:00:00+00:00',
                'channels': {'telegram': {'status': 'failed'}}}

    def analytics(self, days):
        self.analytics_days = days
        return None

    def list_editions(self, **filters):
        self.calls.append(filters)
        return [self.edition]

    def get_edition(self, edition_id):
        return self.edition if str(edition_id) == '7' else None

    def get_settings(self):
        return {'config': {'llm_provider': 'gemini', 'llm_model': 'm',
                           'min_score': 50, 'max_posts': 15},
                'providers': {'gemini': {'label': 'Google Gemini', 'env_key': 'SEGREDO',
                                         'models': [{'id': 'm', 'label': 'Modelo M'}]}},
                'configured': {'gemini': True, 'telegram': False}}

    def list_jobs(self):
        return self.jobs

    def submit(self, action, actor, args):
        self.calls.append((action, actor, args))
        self.jobs.append({'id': 8, 'action': action, 'actor': actor,
                          'status': 'queued', 'args': 'SEGREDO'})
        return 8


class DashboardTest(unittest.TestCase):
    def setUp(self):
        self.backend = FakeBackend()
        self.app = self._create()

    def _create(self, allow_actions=False):
        return validator(create_app(self.backend, username='alice', password='local-pass',
                                    allow_actions=allow_actions))

    def request(self, path, *, method='GET', auth=True, fields=None, headers=None):
        path, _, query = path.partition('?')
        raw = urlencode(fields or {}).encode('ascii')
        environ = {}
        setup_testing_defaults(environ)
        environ.update({
            'PATH_INFO': path, 'QUERY_STRING': query, 'REQUEST_METHOD': method,
            'CONTENT_TYPE': 'application/x-www-form-urlencoded', 'CONTENT_LENGTH': str(len(raw)),
            'wsgi.input': BytesIO(raw), 'HTTP_HOST': 'localhost:8796',
            **(headers or {}),
        })
        if auth:
            if getattr(self, '_session_app', None) is not self.app:
                login = self.request('/admin/login', auth=False)
                csrf = re.search(r'name="csrf" value="([^"]+)"', login['body']).group(1)
                reply = self.request('/admin/login', auth=False, method='POST',
                                     fields={'username': 'alice', 'password': 'local-pass', 'csrf': csrf},
                                     headers={'HTTP_COOKIE': login['headers']['Set-Cookie'].split(';')[0]})
                self.assertEqual(reply['status'], 303)
                self._session_app = self.app
                self._session_cookie = reply['headers']['Set-Cookie'].split(';')[0]
            environ['HTTP_COOKIE'] = '; '.join(filter(None, [self._session_cookie, environ.get('HTTP_COOKIE')]))
        response = {}

        def start(status, pairs):
            response.update(status=int(status.split()[0]), headers=dict(pairs))

        result = self.app(environ, start)
        response['body'] = b''.join(result).decode()
        result.close()
        return response

    def test_document_includes_styles_with_matching_policy_hash(self):
        response = self.request('/')
        css = re.search(r'<style>(.*?)</style>', response['body'], re.S).group(1)
        digest = base64.b64encode(hashlib.sha256(css.encode()).digest()).decode()
        self.assertIn(f"style-src 'sha256-{digest}'", response['headers']['Content-Security-Policy'])
        self.assertNotIn('rel="stylesheet"', response['body'])

    def test_period_filter_passes_only_supported_windows_to_backend(self):
        self.assertEqual(self.request('/?dias=30')['status'], 200)
        self.assertEqual(self.backend.analytics_days, 30)
        self.assertEqual(self.request('/?dias=15')['status'], 400)

    def fields(self, path, action):
        body = self.request(path)['body']
        form = re.search(fr'<form method="post" action="/acao/{action}">(.*?)</form>',
                         body, flags=re.DOTALL).group(1)
        return dict(re.findall(r'type="hidden" name="([^"]+)" value="([^"]*)"', form))

    def test_authentication_and_read_only(self):
        response = self.request('/', auth=False)
        self.assertEqual(response['status'], 401)
        self.assertIn('/admin/login', response['body'])
        self.assertEqual(self.request('/painel.css', auth=False)['status'], 401)
        self.assertIn('Modo leitura', self.request('/')['body'])
        self.assertEqual(self.request('/acao/preview', method='POST')['status'], 403)
        self.assertEqual(self.backend.calls, [])

    def test_views_omits_private_data_and_filters_urls(self):
        home = self.request('/')['body']
        self.assertIn('Fonte indisponível', home)
        self.assertIn('Resumos em cache', home)
        self.assertIn('20/11/2026 08:00', home)
        detail = self.request('/edicao/7')['body']
        self.assertIn('Resumo editorial', detail)
        self.assertIn('&lt;script&gt;injetado', detail)
        self.assertIn('https://news.ycombinator.com/item?id=27', detail)
        self.assertNotIn('javascript:', detail)
        self.assertNotIn('SEGREDO', home + detail + self.request('/configuracao')['body'])
        self.assertEqual(self.request('/edicao/desconhecida')['status'], 404)
        self.assertEqual(self.request('/edicao/9223372036854775808')['status'], 404)

    def test_history_and_weekly_are_read_only(self):
        result = self.request('/historico?q=resumo&tag=Python&date_from=2026-11-01&date_to=2026-11-19')
        self.assertEqual(result['status'], 200)
        self.assertEqual(self.backend.calls[-1], {'query': 'resumo', 'tag': 'Python',
                                                   'date_from': '2026-11-01', 'date_to': '2026-11-19'})
        self.assertEqual(self.request('/historico?date_from=2026-13-01')['status'], 400)
        self.assertIn('Resumo editorial', self.request('/semanal')['body'])
        self.assertEqual(self.backend.jobs, [])

    def test_channel_previews_show_exact_text_and_delivery_notes_are_sanitized(self):
        telegram = ["<b>Título</b> &amp; <script>bruto</script>\n", "Parte dois\r\n"]
        whatsapp = ["*Título* & contexto\n"]
        self.backend.edition["content"]["preview"] = {"telegram": telegram, "whatsapp": whatsapp}
        self.backend.edition["deliveries"][1].update(
            status="failed", error="WhatsApp desconectado: reconecte a instância na Evolution API.")
        detail = self.request("/edicao/7")["body"]
        self.assertIn("Telegram (código-fonte HTML)", detail)
        self.assertIn("Parte 2", detail)
        self.assertIn("WhatsApp desconectado. Reconecte a instância na Evolution API.", detail)
        self.assertIn("Confirme o recebimento no destino", detail)
        self.assertNotIn("SEGREDO", detail)
        self.assertNotIn("<script>", detail)
        rendered = re.findall(r"<pre><code>(.*?)</code></pre>", detail, flags=re.DOTALL)
        self.assertEqual([unescape(text) for text in rendered], telegram + whatsapp)

    def test_configuration_can_be_enabled_without_delivery_actions(self):
        self.app = validator(create_app(self.backend, username='alice', password='local-pass',
                                        allow_actions=False, allow_settings=True))
        fields = {**self.fields('/configuracao', 'settings'), 'min_score': '60',
                  'max_posts': '12', 'telegram_enabled': 'on', 'model': 'gemini|m'}
        self.assertEqual(self.request('/acao/settings', method='POST', fields=fields)['status'], 303)
        self.assertEqual(self.backend.calls[-1][2]['config']['min_score'], 60)
        self.assertEqual(self.request('/acao/preview', method='POST')['status'], 403)

    def test_action_requires_post_auth_csrf_and_valid_origin(self):
        self.app = self._create(allow_actions=True)
        fields = self.fields('/', 'preview')
        self.assertEqual(self.request('/acao/preview')['status'], 404)
        self.assertEqual(self.request('/acao/preview', method='POST', fields=fields, auth=False)['status'], 401)
        self.assertEqual(self.request('/acao/preview', method='POST', fields={**fields, 'csrf': 'inválido'})['status'], 403)
        self.assertEqual(self.request('/acao/preview', method='POST', fields=fields,
                                      headers={'HTTP_ORIGIN': 'https://example.com'})['status'], 403)
        response = self.request('/acao/preview', method='POST', fields=fields,
                                headers={'HTTP_ORIGIN': 'http://localhost:8796'})
        self.assertEqual(response['status'], 303)
        self.assertEqual(self.backend.calls, [('preview', 'alice', {'request_id': fields['request_id']})])
        jobs = self.request(response['headers']['Location'])['body']
        self.assertIn('Solicitação registrada', jobs)
        self.assertNotIn('SEGREDO', jobs)

    def test_settings_and_retry_validation(self):
        self.app = self._create(allow_actions=True)
        fields = {**self.fields('/configuracao', 'settings'), 'min_score': '50', 'max_posts': '15',
                  'telegram_enabled': 'on', 'model': 'gemini|m'}
        bad_model = self.request('/acao/settings', method='POST', fields={**fields, 'model': 'gemini|outro'})
        self.assertEqual(bad_model['status'], 400)
        self.assertIn('value="" selected disabled', bad_model['body'])
        invalid = self.request('/acao/settings', method='POST', fields={**fields, 'max_posts': '999'})
        self.assertEqual(invalid['status'], 400)
        self.assertIn('value="999"', invalid['body'])
        self.assertIn('para o máximo de notícias', invalid['body'])
        no_channels = self.request('/acao/settings', method='POST', fields={**fields, 'telegram_enabled': ''})
        self.assertEqual(no_channels['status'], 400)
        self.assertIn('role="alert"><span class="feedback-emoji" aria-hidden="true">⚠️</span> '
                      'Mantenha pelo menos um canal ativo.', no_channels['body'])
        self.assertEqual(self.backend.jobs, [])
        self.assertEqual(self.request('/acao/settings', method='POST', fields=fields)['status'], 303)
        config = self.backend.calls[-1][2]['config']
        self.assertTrue(config['telegram_enabled'])
        self.assertFalse(config['whatsapp_enabled'])

        self.backend.edition['current_destinations'] = {
            'channels': {'telegram': '••••1234'}, 'fingerprint': 'a' * 24,
        }
        detail = self.request('/edicao/7')['body']
        self.assertIn('Publicar em Telegram ••••1234', detail)
        self.assertEqual(self.fields('/edicao/7', 'publish')['fingerprint'], 'a' * 24)
        self.assertIn('Repetir entrega no Telegram', detail)
        self.assertNotIn('Repetir entrega no WhatsApp', detail)
        fields = self.fields('/edicao/7', 'retry')
        self.assertEqual(self.request('/acao/retry', method='POST', fields={**fields, 'channel': 'outro'})['status'], 400)
        self.assertEqual(self.request('/acao/retry', method='POST', fields={**fields, 'channel': 'whatsapp'})['status'], 409)
        self.assertEqual(self.request('/acao/retry', method='POST', fields=fields)['status'], 303)
        self.assertEqual(self.backend.calls[-1][2]['channel'], 'telegram')

    def test_settings_restore_fields_after_expired_csrf_and_reject_cross_site(self):
        self.app = self._create(allow_actions=True)
        fields = {**self.fields('/configuracao', 'settings'), 'min_score': '62',
                  'max_posts': '11', 'whatsapp_enabled': 'on', 'model': 'gemini|m'}
        self.app = self._create(allow_actions=True)
        headers = {'HTTP_ORIGIN': 'null', 'HTTP_SEC_FETCH_SITE': 'same-origin'}
        expired = self.request('/acao/settings', method='POST', fields=fields, headers=headers)
        self.assertEqual(expired['status'], 403)
        self.assertIn('A confirmação expirou.', expired['body'])
        self.assertIn('value="62"', expired['body'])
        self.assertIn('value="11"', expired['body'])
        self.assertIn('name="whatsapp_enabled" checked', expired['body'])
        self.assertEqual(self.backend.jobs, [])

        fields.update(re.findall(r'type="hidden" name="([^"]+)" value="([^"]*)"', expired['body']))
        for site in ('cross-site', 'same-site', ''):
            result = self.request('/acao/settings', method='POST', fields=fields,
                                  headers={**headers, 'HTTP_SEC_FETCH_SITE': site})
            self.assertEqual(result['status'], 403)
        self.assertEqual(self.backend.jobs, [])
        self.assertEqual(self.request('/acao/settings', method='POST', fields=fields, headers=headers)['status'], 303)


if __name__ == '__main__':
    unittest.main()
