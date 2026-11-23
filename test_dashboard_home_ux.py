"""Protect the home page against mixing delivery results between editions."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from dashboard_assets.views import home_view
from dashboard_backend import DashboardBackend
from operations import Store

class HomeOverviewTests(TestCase):
    def test_latest_readable_edition_and_its_delivery_statuses(self):
        with TemporaryDirectory() as folder:
            path = Path(folder) / "operations.db"
            store = Store(path)
            first_run = store.begin_run("manual", "test", "gemini", "model")
            first = store.create_edition(first_run, {"items": []}, "partial")
            store.prepare_deliveries(first, [("telegram", 1, "hello")])
            store.set_delivery(first, "telegram", 1, "sending")
            store.set_delivery(first, "telegram", 1, "accepted")
            second_run = store.begin_run("manual", "test", "gemini", "model")
            article = {"post": {"id": 861, "title": "A notícia"}, "summary": {"tldr": "<resumo>"}}
            second = store.create_edition(second_run, {"items": [article]}, "partial")
            store.prepare_deliveries(second, [("whatsapp", 1, "hello")])
            store.set_delivery(second, "whatsapp", 1, "failed", error="WhatsApp desconectado: reconecte a instância na Evolution API.")
            draft_run = store.begin_run("manual", "test", "gemini", "model")
            draft = store.create_edition(draft_run, {"items": []}, "draft")
            overview = DashboardBackend(path=path, timer=lambda: "2026-11-24T11:00:00+00:00").overview()

        self.assertEqual(overview["latest_edition"]["id"], second)
        self.assertEqual(overview["edition_channels"]["telegram"]["status"], "not_run")
        self.assertEqual(overview["channels"]["telegram"]["status"], "accepted")
        html = home_view(overview, "", False, None)
        first_block = html.split("Hoje em 90 segundos")[0]
        self.assertIn(f'/edicao/{second}', first_block)
        self.assertNotIn(f'/edicao/{draft}', html)
        self.assertIn('Desconectado', first_block)
        self.assertIn('Sem envio', first_block)
        self.assertNotIn('partes aceitas', first_block)
        self.assertIn('&lt;resumo&gt;', html)
