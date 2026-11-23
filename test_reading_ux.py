from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from wsgiref.validate import validator

from dashboard import create_app
from dashboard_backend import DashboardBackend
from operations import Store
import test_dashboard


class ReadingUXTest(unittest.TestCase):
    def test_settings_model_selection_keeps_the_superseded_active_model_editable(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "test.db"
            store = Store(path)
            offered = ("gemini-3.5-flash-lite", "gemini-2.5-flash")
            backend = DashboardBackend(path=path, allow_settings=True, gemini_only=True, gemini_models=offered)
            data = backend.get_settings()
            self.assertEqual(tuple(m["id"] for m in data["providers"]["gemini"]["models"]), offered)

            old_config = {**data["config"], "llm_model": "gemini-3-flash-preview"}
            with self.assertRaises(ValueError):
                backend.submit("settings", "test", {"config": old_config})
            store.save_config(old_config, "test")
            job_id = backend.submit("settings", "test", {"config": {**old_config, "min_score": 60}})
            self.assertEqual(backend.get_settings_job(job_id)["config"]["min_score"], 60)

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
        job = {"id": 8, "status": "queued", "config": {"llm_provider": "gemini", "llm_model": "m", "max_posts": 12}}
        harness.backend.get_settings_job = lambda id: job if id == 8 else None
        pending = harness.request(reply["headers"]["Location"])
        self.assertIn("Aguardando aplicação", pending["body"])
        self.assertIn('value="12"', pending["body"])
        self.assertEqual(pending["headers"]["Refresh"], "2; url=/configuracao?submitted=8&check=1")
        self.assertNotIn("Refresh", harness.request("/configuracao?submitted=8&check=4")["headers"])
        job.update(status="completed")
        completed = harness.request(reply["headers"]["Location"])
        self.assertIn("Configuração aplicada.", completed["body"])
        self.assertNotIn("Refresh", completed["headers"])
        job.update(status="failed", error="SEGREDO")
        failure = harness.request(reply["headers"]["Location"])["body"]
        self.assertIn("Configuração não aplicada.", failure)
        self.assertIn('value="12"', failure)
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
