import json
import unittest

from radar_analysis import DAY, FIELDS, analyze

NOW = 1_800_000_000


def row(number, *, title="New OpenTelemetry releases trace analyzer", url=None, when=NOW,
        published=NOW - 3_600, score=1, comments=0):
    return dict(id=number, title=title, url=url, feed="newstories", published_at=published,
                observed_at=when, score=score, comments=comments, position=1)


def pair():
    return [
        row(3, url="https://first.example/otel", title="OpenTelemetry changes trace storage limits"),
        row(4, url="https://second.example/case-study", title="Datadog customer migrates logging index workflow"),
    ]


def response(key, refs):
    return {"signals": [{"id": key, **{
        field: {"text": "Análise sustentada na fonte.", "source_ids": refs} for field in FIELDS
    }}]}


class AnalysisTests(unittest.TestCase):
    def test_canonical_and_similar_titles_group_one_viral_event(self):
        rows = [
            row(1, url="https://first.example/otel?utm_source=email", score=300),
            row(2, url="http://www.first.example/otel#discussion"),
            row(3, url="https://other.example/launch", title="OpenTelemetry releases new trace analyzer"),
        ]
        signals = analyze(rows, now=NOW, generate=lambda *_: self.fail("evento isolado não usa Gemini"))
        self.assertEqual([], signals["weekly"])
        signal = signals["signals"][0]
        self.assertEqual("emerging", signal["status"])
        self.assertEqual(1, signal["evidence_factors"]["events"])
        self.assertEqual(1, signal["evidence_factors"]["possibly_independent_events"])
        self.assertEqual({1, 2, 3}, {source["id"] for source in signal["sources"]})
        self.assertFalse(signal["evidence_factors"]["verified_externally"])

    def test_momentum_uses_timed_deltas_without_imputing_missing_points(self):
        observations = [
            row(3, when=NOW - 3600, published=NOW - 4800, score=5, comments=None),
            row(3, when=NOW, published=NOW - 4800, score=15, comments=2),
        ]
        signal = analyze(observations, now=NOW)["signals"][0]
        self.assertGreater(signal["traction"], 0)
        self.assertEqual(10.0, signal["traction_factors"]["growth_points_per_hour"])
        self.assertIsNone(signal["traction_factors"]["growth_comments_per_hour"])
        self.assertEqual(NOW - 3600, signal["first_seen"])
        self.assertEqual(NOW, signal["last_seen"])

    def test_synthesis_validates_source_ids_and_keeps_factual_counts(self):
        report = analyze(pair(), now=NOW, generate=lambda *_: response("infra:observabilidade", [999]))
        self.assertFalse(report["synthesized"])
        self.assertEqual(["infra:observabilidade"], report["weekly"])
        valid = analyze(pair(), now=NOW, generate=lambda *_: response("infra:observabilidade", [3, 4]))
        signal = valid["signals"][0]
        self.assertTrue(valid["synthesized"])
        self.assertIn("2 discussão", signal["fact"])
        self.assertEqual([3, 4], signal["references"]["hypothesis"])
        self.assertEqual("watching", signal["status"])
        self.assertEqual({"at": NOW, "status": "fresh"}, signal["synthesis"])
        json.dumps(valid)

    def test_synthesis_is_reused_only_while_references_belong_to_signal(self):
        first = analyze(pair(), now=NOW, generate=lambda *_: response("infra:observabilidade", [3, 4]))
        continued = analyze(pair(), now=NOW + 2 * 3600, previous=first)
        self.assertFalse(continued["synthesized"])
        signal = continued["signals"][0]
        self.assertEqual({"at": NOW, "status": "previous"}, signal["synthesis"])
        self.assertEqual("Análise sustentada na fonte.", signal["hypothesis"])
        self.assertIsNone(analyze(pair()[:1], now=NOW + 7200, previous=first)["signals"][0]["synthesis"])

    def test_only_documents_review_and_ignores_republication_in_weekly(self):
        today = pair()[0]
        old = row(4, title="Datadog migrates logging", url="https://second.example/old", published=NOW - 10 * DAY)
        report = analyze([today, old], now=NOW)
        self.assertFalse(report["weekly"])
        signal = report["signals"][0]
        signal["review"] = {"status": "confirmed", "reason": "Evidência revisada", "source_ids": [999], "at": NOW}
        self.assertEqual("watching", analyze([today, old], now=NOW, previous=report)["signals"][0]["status"])
        signal["review"]["source_ids"] = [4]
        reviewed = analyze([today], now=NOW, previous=report)["signals"][0]
        self.assertEqual("confirmed", reviewed["status"])
        self.assertIn(4, {source["id"] for source in reviewed["sources"]})
