import re
import unittest
from unittest.mock import Mock

from dashboard import create_app
import test_dashboard
from wsgiref.validate import validator


class AdminSessionTests(unittest.TestCase):
    request = test_dashboard.DashboardTest.request

    def setUp(self):
        self.backend = test_dashboard.FakeBackend()
        self.clock = Mock(return_value=100)
        self.app = validator(create_app(self.backend, username='alice', password='local-pass',
                                        allow_settings=True, allow_preview=True, secure_cookie=True,
                                        session_clock=self.clock, session_ttl=60))

    def test_logout_revokes_cookie_and_link_requires_login(self):
        self.assertEqual(self.request('/admin', auth=False)['status'], 303)
        form = self.request('/admin/login', auth=False)
        self.assertIn('Secure', form['headers']['Set-Cookie'])
        self.assertIn('HttpOnly', form['headers']['Set-Cookie'])
        home = self.request('/admin')
        self.assertEqual(home['status'], 200)
        token = re.search('name="csrf" value="([^"]+)"', home['body']).group(1)
        self.assertEqual(self.request('/admin/logout', method='POST', fields={'csrf': 'inválido'})['status'], 403)
        self.assertEqual(self.request('/admin/logout', method='POST', fields={'csrf': token})['status'], 303)
        for path in ('/newsletter', '/configuracao', '/jobs'):
            self.assertEqual(self.request(path)['status'], 401)
        self.assertEqual(self.request('/acao/preview', method='POST', fields={'csrf': token})['status'], 401)

    def test_session_expires_and_preview_has_separate_permission(self):
        home = self.request('/admin')
        body = re.search('<form method="post" action="/acao/preview">(.*?)</form>', home['body'], re.S).group(1)
        fields = dict(re.findall(r'name="([^"]+)" value="([^"]+)"', body))
        self.assertEqual(self.request('/acao/preview', method='POST', fields=fields)['status'], 303)
        self.assertEqual(self.request('/acao/publish', method='POST', fields=fields)['status'], 403)
        self.clock.return_value = 160
        self.assertEqual(self.request('/acao/preview', method='POST', fields=fields)['status'], 401)

    def test_old_bookmark_returns_through_login(self):
        page = self.request('/admin/login?next=%2Fhistorico', auth=False)
        csrf = re.search(r'name="csrf" value="([^"]+)"', page['body']).group(1)
        headers = {'HTTP_COOKIE': page['headers']['Set-Cookie'].split(';')[0]}
        form = {'csrf': csrf, 'next': '/historico', 'username': 'alice', 'password': 'wrong'}
        self.assertEqual(self.request('/admin/login', method='POST', fields=form,
                                      headers=headers, auth=False)['status'], 401)
        form['password'] = 'local-pass'
        result = self.request('/admin/login', method='POST', fields=form, headers=headers, auth=False)
        self.assertEqual(result['headers']['Location'], '/historico')
        self.assertNotEqual(result['headers']['Set-Cookie'].split(';')[0], headers['HTTP_COOKIE'])

    def test_different_sessions_require_their_own_token(self):
        fields = test_dashboard.DashboardTest.fields(self, '/', 'preview')
        self._session_app = None
        self.assertEqual(self.request('/acao/preview', method='POST', fields=fields)['status'], 403)
