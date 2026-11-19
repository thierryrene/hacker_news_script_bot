from unittest import TestCase

from wsgiref.validate import validator

from dashboard import create_app
import test_dashboard


class RadarUI(TestCase):
    request = test_dashboard.DashboardTest.request

    def setUp(self):
        self.backend = test_dashboard.FakeBackend()
        self.app = validator(create_app(self.backend, username="alice", password="local-pass"))

    def test_disabled_preserves_existing_navigation_and_returns_not_found(self):
        self.assertNotIn('href="/radar"', self.request("/")["body"])
        self.assertEqual(self.request("/radar")["status"], 404)

    def test_enabled_is_private_and_secondary(self):
        self.backend.radar_enabled = True
        self.app = validator(create_app(self.backend, username="alice", password="local-pass"))
        self.backend.radar = lambda days, theme: self.fail("Home must not read the Radar analysis.")
        self.assertIn('href="/radar"', self.request("/")["body"])
        self.assertEqual(self.request("/radar", auth=False)["status"], 401)

    def test_flag_reloads_without_restarting_app(self):
        self.backend.radar_enabled = True
        self.assertIn('href="/radar"', self.request("/")["body"])
        self.backend.radar_enabled = False
        self.assertNotIn('href="/radar"', self.request("/")["body"])
        self.assertEqual(self.request("/radar")["status"], 404)

    def test_filters_cards_and_safe_source_output(self):
        self.backend.radar_enabled = True

        def get_report(days, theme):
            self.assertEqual((days, theme), (30, "Infraestrutura"))
            return {
                "generated_at": 1700000000,
                "weekly": ["infra"],
                "coverage": {"checks": 2, "successful": 1, "failed": 1,
                             "first_at": 1700000000, "last_at": 1700003600},
                "signals": [{
                    "id": "infra", "title": "<script>publicação</script>", "theme": "Infraestrutura",
                    "status": "watching", "traction": 60, "evidence": "Preliminar",
                    "fact": "Fato", "fact_source_ids": [123],
                    "sources": [{"id": 123, "title": "Fonte", "url": "https://example.org/report",
                                 "kind": "primary"}, {"id": 223, "title": "Origem",
                                                      "url": "javascript:ignored"}],
                    "timeline": [{"at": 1700000000, "traction": 42}],
                }],
            }

        self.backend.radar = get_report
        self.app = validator(create_app(self.backend, username="alice", password="local-pass"))
        response = self.request("/radar?dias=30&tema=Infraestrutura")
        self.assertEqual(response["status"], 200)
        for content in ("Síntese semanal", 'href="#radar-sinal-1"', "Em acompanhamento",
                        "Confirmados ou enfraquecidos", 'value="60"',
                        "&lt;script&gt;", "https://example.org/report", "1 com falha", "Primeira coleta"):
            self.assertIn(content, response["body"])
        self.assertNotIn("javascript:", response["body"])
        self.assertEqual(self.request("/radar?dias=8")["status"], 400)
