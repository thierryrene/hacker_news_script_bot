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
            self.assertEqual(days, 30)
            self.assertIn(theme, ("Infraestrutura", ""))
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
        for content in ("Síntese semanal", 'href="/radar/sinal/infra?dias=30&amp;tema=Infraestrutura"', "Em acompanhamento",
                        "Confirmados ou enfraquecidos", 'value="60"',
                        "&lt;script&gt;", "1 com falha", "Primeira coleta"):
            self.assertIn(content, response["body"])
        self.assertNotIn("https://example.org/report", response["body"])
        detail = self.request("/radar/sinal/infra?dias=30&tema=Infraestrutura")
        self.assertEqual(detail["status"], 200)
        self.assertIn("https://example.org/report", detail["body"])
        self.assertIn("radar-fonte-1-123", detail["body"])
        self.assertIn("fonte=123", detail["body"])
        self.assertNotIn("javascript:", detail["body"])
        self.assertEqual(self.request("/radar?dias=8")["status"], 400)

    def test_comparison_uses_shared_window_and_requires_two_distinct_signals(self):
        self.backend.radar_enabled = True
        self.backend.radar = lambda days, theme: {"signals": [
            {"id": "first", "title": "Primeiro", "traction": 70},
            {"id": "second", "title": "Segundo", "traction": 42},
        ]}
        response = self.request("/radar/comparar?dias=30&tema=&sinal=second&sinal=first")
        self.assertEqual(response["status"], 200)
        self.assertIn("Comparação de sinais", response["body"])
        self.assertLess(response["body"].index("Segundo"), response["body"].index("Primeiro"))
        self.assertEqual(self.request("/radar/comparar?sinal=first&sinal=first")["status"], 400)
        self.assertEqual(self.request("/radar/comparar?sinal=first&sinal=unknown")["status"], 404)

    def test_reference_opens_correct_page_of_sources(self):
        self.backend.radar_enabled = True
        self.backend.radar = lambda days, theme: {"signals": [
            {"id": "infra", "title": "Infraestrutura", "references": {"fact": [22]},
             "sources": [{"id": n, "title": f"Documento {n:02d}"} for n in range(1, 24)]},
        ]}
        page_one = self.request("/radar/sinal/infra")["body"]
        self.assertIn("Próximas fontes", page_one)
        self.assertIn("fonte=22#radar-fonte-1-22", page_one)
        self.assertNotIn("Documento 22", page_one)
        page_two = self.request("/radar/sinal/infra?fonte=22")["body"]
        self.assertIn('id="radar-fonte-1-22"', page_two)
        self.assertIn("Documento 22", page_two)
        self.assertNotIn("Documento 01", page_two)
