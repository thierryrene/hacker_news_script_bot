from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from wsgiref.validate import validator

from dashboard import create_app
from operations import Store
import test_dashboard


class ReadingUXTest(unittest.TestCase):
    def test_history_uses_sao_paulo_date_and_historical_model(self):
        with TemporaryDirectory() as tmp:
            store = Store(Path(tmp) / "test.db")
            for stamp, model in (("2026-11-21T02:59:59+00:00", "older"), ("2026-11-21T03:00:00+00:00", "newer")):
                with patch("operations._now", return_value=stamp):
                    run = store.begin_run("scheduled", "test", "gemini", model)
                    store.create_edition(run, {}, "ready")
            day = "2026-11-20"
            rows = store.list_editions(date_from=day, date_to=day, include_model=True)
            self.assertEqual([row["model"] for row in rows], ["older"])

    def test_confirmation_stays_on_form_and_sanitizes_failure(self):
        harness = test_dashboard.DashboardTest()
        harness.setUp()
        harness.app = validator(create_app(harness.backend, username="alice", password="local-pass",
                                           allow_actions=False, allow_settings=True))
        fields = {**harness.fields("/configuracao", "settings"), "min_score": "50", "max_posts": "15",
                  "telegram_enabled": "on", "model": "gemini|m"}
        reply = harness.request("/acao/settings", method="POST", fields=fields)
        self.assertEqual(reply["headers"]["Location"], "/configuracao?submitted=8")
        job = {"id": 8, "status": "queued"}
        harness.backend.get_settings_job = lambda id: job if id == 8 else None
        self.assertIn("Recebida", harness.request(reply["headers"]["Location"])["body"])
        job.update(status="completed")
        self.assertIn("Aplicada", harness.request(reply["headers"]["Location"])["body"])
        job.update(status="failed", error="SEGREDO")
        failure = harness.request(reply["headers"]["Location"])["body"]
        self.assertIn("Recusada", failure)
        self.assertNotIn("SEGREDO", failure)
        self.assertEqual(len(harness.backend.jobs), 1)

    def test_weekly_filter_and_edition_jump_links(self):
        harness = test_dashboard.DashboardTest()
        harness.setUp()
        self.assertIn("Resumo editorial", harness.request("/semanal?tema=Python")["body"])
        self.assertNotIn("Resumo editorial", harness.request("/semanal?tema=IA")["body"])
        detail = harness.request("/edicao/7")["body"]
        self.assertIn('href="#noticias"', detail)
        self.assertIn('id="entregas"', detail)
