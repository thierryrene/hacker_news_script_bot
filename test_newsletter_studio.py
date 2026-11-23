from datetime import datetime, timezone
from email import policy
from email.parser import BytesParser
from html import unescape
from pathlib import Path
import re
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from wsgiref.validate import validator

from dashboard import create_app
from newsletter_scheduler import run_due
from newsletter_studio import Studio, html_email, mime_email, seed_edition, validate_series
import test_dashboard

REPORT = {
    'posts': 8, 'editions': 3, 'topics': [{'name': 'Infraestrutura', 'count': 4}],
    'headlines': [{'id': 123, 'title': 'Artigo <teste>', 'summary': 'Sugestão com dados.',
                   'url': 'https://example.org/relatorio'}], 'signal': None,
}


def form_fields(page):
    return {key: unescape(value) for key,value in re.findall(
        r'<input type="hidden" name="([^"]+)" value="([^"]+)"', page,
    )}


class NewsletterTest(unittest.TestCase):
    def setUp(self):
        fixture = TemporaryDirectory()
        self.addCleanup(fixture.cleanup)
        self.studio = Studio(Path(fixture.name)/'newsletter.db')
        self.studio.initialize()

    def test_automatic_series_respects_cadence_and_creates_one_per_slot(self):
        form = {'name': 'Radar semanal','prefix':'Radar','enabled':'on',
                'cadence':'weekly','weekday':'0','days':'7','hour':'09:30','template':'radar',
                'footer':'Até a próxima','cta_label':'Ler mais','cta_link':'https://example.org/radar'}
        with patch('newsletter_studio._now', return_value='2026-11-22T18:00:00+00:00'):
            self.studio.save_series(validate_series(form), request_key='series')
        calls = []
        def editorial(days, day):
            calls.append((days, day))
            return REPORT
        before = datetime(2026,11,23,12,29,tzinfo=timezone.utc)
        due = datetime(2026,11,23,12,31,tzinfo=timezone.utc)
        self.assertEqual(run_due(self.studio,editorial,before),0)
        self.assertEqual(run_due(self.studio,editorial,due),1)
        self.assertEqual(run_due(self.studio,editorial,due),0)
        self.assertEqual(run_due(self.studio,editorial,datetime(2026,11,24,13,tzinfo=timezone.utc)),0)
        self.assertEqual(len(calls),1)
        edition, = self.studio.editions()
        self.assertEqual(edition['state'],'draft')
        self.assertEqual(edition['payload']['blocks'][-1]['label'],'Ler mais')
        self.assertIn('Radar · Infraestrutura',edition['payload']['subject'])

    def test_html_and_mime_exports_escape_content_and_keep_plain_text(self):
        payload = seed_edition(REPORT)
        payload['blocks'][0]['body'] = '<script>alert(1)</script>'
        text = html_email(payload)
        self.assertNotIn('<script>',text)
        self.assertIn('&lt;script&gt;',text)
        self.assertIn('mso-hide:all',text)
        email = BytesParser(policy=policy.default).parsebytes(mime_email(payload))
        self.assertEqual(email['Subject'], payload['subject'])
        self.assertNotIn('To',email)
        self.assertIn('alert(1)',email.get_body(preferencelist=('plain',)).get_content())
        self.assertIn('https://example.org/relatorio',email.get_body(preferencelist=('html',)).get_content())

    def test_editor_keeps_revisioned_exports_and_rejects_stale_updates(self):
        harness = test_dashboard.DashboardTest()
        harness.setUp()
        harness.backend.editorial = lambda days: REPORT
        harness.app = validator(create_app(harness.backend, username='alice',password='local-pass',newsletter=self.studio))
        home = harness.request('/newsletter')
        self.assertEqual(home['status'],200)
        csrf = form_fields(home['body'])['csrf']
        create = {'csrf':csrf,'request_key':'a'*32,'days':'7'}
        self.assertEqual(harness.request('/newsletter/criar',method='POST',fields={**create,'csrf':'bad'})['status'],403)
        r=harness.request('/newsletter/criar',method='POST',fields=create)
        self.assertEqual(r['status'],303)
        path=r['headers']['Location']
        self.assertEqual(harness.request('/newsletter/criar',method='POST',fields=create)['headers']['Location'],path)
        draft = self.studio.edition(1)['payload']
        fields = {k:v for k,v in draft.items() if k!='blocks'}
        fields.update(csrf=csrf,subject='Edição revisada',revision='1',count=str(len(draft['blocks'])),intent='ready')
        for i, block in enumerate(draft['blocks']):
            fields.update({f'b{i}_{k}':v for k,v in block.items()})
        result=harness.request(path,method='POST',fields=fields)
        self.assertEqual(result['status'],303)
        self.assertEqual(self.studio.edition(1)['state'],'ready')
        self.assertEqual(harness.request(path,method='POST',fields=fields)['status'],409)
        self.assertIn('Content-Disposition',harness.request(path+'/html?rev=1')['headers'])
        self.assertNotIn('Edição revisada',harness.request(path+'/html?rev=1')['body'])
        self.assertIn('Edição revisada',harness.request(path+'/preview?rev=2')['body'])
        self.assertEqual(harness.request(path+'/eml?rev=2',auth=False)['status'],401)
        self.assertEqual(harness.request('/acao/publish',method='POST',fields={'csrf':csrf})['status'],403)
