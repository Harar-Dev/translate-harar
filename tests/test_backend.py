"""Backend adapter tests: language mapping, scripts and response shape.

No network and no model: the engine call is a fake that records its arguments.
"""
from __future__ import annotations

import unittest

from harar_web.backend import (
    DirectionError,
    HararBackend,
    api_response,
    detect_source,
    direction_for,
    resolve_script,
)

RESULT = {
    "translation": "ውሃ",
    "script": "geez",
    "back_translation": "water",
    "confidence": "medium",
    "alternatives": ["ውሃ ቀዝሕ"],
    "notes": "fixture reply",
    "matched_terms": [{"term": "water", "lexeme_id": "har:water", "gloss": "water"}],
    "model_confidence": "high",
    "roundtrip": 0.62,
    "roundtrip_text": "water",
    "evidence": {"term_coverage": 1.0, "examples": 1, "terms": 1},
}


class RecordingEngine:
    def __init__(self) -> None:
        self.calls: list[dict] = []

    def __call__(self, text, direction, *, script, resources=None, roundtrip=False):
        self.calls.append(
            {"text": text, "direction": direction, "script": script,
             "resources": resources, "roundtrip": roundtrip}
        )
        return dict(RESULT)


class DirectionTest(unittest.TestCase):
    def test_public_directions(self) -> None:
        self.assertEqual(direction_for("en", "har"), "en-har")
        self.assertEqual(direction_for("AM", "HAR"), "am-har")
        self.assertEqual(direction_for("har", "en"), "har-en")

    def test_unsupported_direction_is_explicit(self) -> None:
        with self.assertRaises(DirectionError):
            direction_for("har", "am")
        with self.assertRaises(DirectionError):
            direction_for("en", "am")

    def test_script_defaults_and_override(self) -> None:
        self.assertEqual(resolve_script("en-har"), "geez")
        self.assertEqual(resolve_script("am-har"), "geez")
        self.assertEqual(resolve_script("har-en"), "latin")
        self.assertEqual(resolve_script("en-har", "arabic"), "arabic")
        # English output cannot be Ge'ez or Arabic; the pill is display only.
        self.assertEqual(resolve_script("har-en", "arabic"), "latin")

    def test_bad_script(self) -> None:
        with self.assertRaises(DirectionError):
            resolve_script("en-har", "klingon")

    def test_auto_detection_is_documented_heuristic(self) -> None:
        self.assertEqual(detect_source("hello", "har"), "en")
        self.assertEqual(detect_source("ሰላም", "har"), "am")
        self.assertEqual(detect_source("ውሃ", "en"), "har")


class HararBackendTest(unittest.TestCase):
    def test_routes_text_direction_and_script(self) -> None:
        engine = RecordingEngine()
        backend = HararBackend(translate_fn=engine)
        outcome = backend.translate("hello", "en", "har", script="latin")
        self.assertEqual(outcome.direction, "en-har")
        self.assertEqual(outcome.source, "en")
        self.assertEqual(outcome.script, "latin")
        self.assertEqual(engine.calls[0]["text"], "hello")
        self.assertEqual(engine.calls[0]["direction"], "en-har")
        self.assertEqual(engine.calls[0]["script"], "latin")
        self.assertIsNone(engine.calls[0]["resources"])

    def test_resources_are_forwarded_when_given(self) -> None:
        engine = RecordingEngine()
        marker = object()
        HararBackend(translate_fn=engine, resources=marker).translate("x", "har", "en")
        self.assertIs(engine.calls[0]["resources"], marker)

    def test_auto_source_resolves_before_engine(self) -> None:
        engine = RecordingEngine()
        outcome = HararBackend(translate_fn=engine).translate("ሰላም", "auto", "har")
        self.assertEqual(outcome.source, "am")
        self.assertEqual(engine.calls[0]["direction"], "am-har")

    def test_empty_text_is_rejected_before_the_engine(self) -> None:
        engine = RecordingEngine()
        with self.assertRaises(DirectionError):
            HararBackend(translate_fn=engine).translate("   ", "en", "har")
        self.assertEqual(engine.calls, [])

    def test_api_response_keeps_fork_contract_and_evidence(self) -> None:
        body = api_response(RESULT, source="en")
        self.assertEqual(body["translatedText"], "ውሃ")
        self.assertEqual(body["alternatives"], ["ውሃ ቀዝሕ"])
        self.assertEqual(body["detectedLanguage"]["language"], "en")
        self.assertEqual(body["harar"]["confidence"], "medium")
        self.assertEqual(body["harar"]["script"], "geez")
        self.assertEqual(body["harar"]["roundtrip"], 0.62)
        self.assertEqual(body["harar"]["matchedTerms"][0]["lexeme_id"], "har:water")
        self.assertFalse(body["harar"]["composed"])
        self.assertEqual(body["harar"]["parts"], [])

    def test_api_response_carries_composed_flag_and_parts(self) -> None:
        body = api_response(COMPOSED, source="en")
        self.assertTrue(body["harar"]["composed"])
        self.assertEqual(
            [p["role"] for p in body["harar"]["parts"]], ["stem", "suffix"]
        )
        self.assertEqual(body["harar"]["parts"][0]["lexeme_id"], "gar asin")


COMPOSED = dict(
    RESULT,
    translation="gār asīnziyu",
    script="latin",
    confidence="medium",
    composed=True,
    parts=[
        {"surface": "gār asīn", "lexeme_id": "gar asin", "gloss": "house",
         "role": "stem", "source": "lexicon"},
        {"surface": "-ziyu", "lexeme_id": "", "gloss": "their (possessive suffix)",
         "role": "suffix", "source": "grammar reference: pronouns / possessive-suffix"},
    ],
    notes="Composed from attested parts; not attested as a phrase.",
)


class CountingEngine:
    def __init__(self, result: dict | None = None) -> None:
        self.calls: list[tuple] = []
        self.result = result or RESULT

    def __call__(self, text, direction, *, script, resources=None, roundtrip=False):
        self.calls.append((text, direction, script, roundtrip))
        return dict(self.result)


class BackendCacheTest(unittest.TestCase):
    def test_repeat_uses_normalized_key_and_marks_cached(self) -> None:
        engine = CountingEngine()
        backend = HararBackend(translate_fn=engine)
        first = backend.translate("Water", "en", "har")
        second = backend.translate("  water  ", "en", "har")
        self.assertFalse(first.cached)
        self.assertTrue(second.cached)
        self.assertEqual(len(engine.calls), 1)

    def test_script_and_roundtrip_are_separate_entries(self) -> None:
        engine = CountingEngine()
        backend = HararBackend(translate_fn=engine)
        backend.translate("water", "en", "har", script="geez")
        backend.translate("water", "en", "har", script="arabic")
        backend.translate("water", "en", "har", script="geez", roundtrip=True)
        self.assertEqual(len(engine.calls), 3)
        self.assertTrue(backend.translate("water", "en", "har", script="arabic").cached)

    def test_composed_result_is_cached_and_kept_per_roundtrip_mode(self) -> None:
        engine = CountingEngine(COMPOSED)
        backend = HararBackend(translate_fn=engine)
        first = backend.translate("their house", "en", "har", script="latin")
        second = backend.translate("their house", "en", "har", script="latin")
        self.assertFalse(first.cached)
        self.assertTrue(second.cached)
        self.assertTrue(second.result["composed"])
        self.assertEqual(len(engine.calls), 1)
        # A round-trip request is a different mode, so it is not served the
        # plain composed entry.
        backend.translate("their house", "en", "har", script="latin", roundtrip=True)
        self.assertEqual(len(engine.calls), 2)

    def test_failed_translation_is_not_cached(self) -> None:
        class EmptyEngine:
            def __init__(self) -> None:
                self.calls = 0

            def __call__(self, text, direction, *, script, resources=None, roundtrip=False):
                self.calls += 1
                return dict(RESULT, translation="", notes="engine error after retry: bad JSON")

        engine = EmptyEngine()
        backend = HararBackend(translate_fn=engine)
        backend.translate("x", "en", "har")
        backend.translate("x", "en", "har")
        self.assertEqual(engine.calls, 2)


if __name__ == "__main__":
    unittest.main()
