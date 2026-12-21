"""Handler tests: the HTTP-agnostic layer, with a fake translation backend.

Why a fake backend: these tests pin request validation and response shaping,
not model quality.  No network and no SUBQ_API_KEY are involved.
"""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from harar_web.backend import DirectionError, TranslationOutcome
from harar_web.feedback import submit_feedback
from harar_web.service import (
    handle_feedback,
    handle_languages,
    handle_suggest,
    handle_translate,
)

RESULT = {
    "translation": "ውሃ",
    "script": "geez",
    "back_translation": "water",
    "confidence": "high",
    "alternatives": ["ውሃ ቀዝሕ"],
    "notes": "fixture",
    "matched_terms": [],
    "model_confidence": "high",
    "roundtrip": 0.8,
    "roundtrip_text": "water",
    "evidence": {"term_coverage": 1.0},
}


class FakeBackend:
    def __init__(self, error: Exception | None = None) -> None:
        self.error = error
        self.calls: list[tuple] = []
        self.roundtrips: list[bool] = []

    def translate(self, text, source, target, *, script=None, roundtrip=False):
        if self.error:
            raise self.error
        self.calls.append((text, source, target, script))
        self.roundtrips.append(roundtrip)
        used_source = "en" if source == "auto" else source
        return TranslationOutcome(
            result=dict(RESULT),
            source=used_source,
            target=target,
            direction=f"{used_source}-{target}",
            script=script or "geez",
        )


class TranslateHandlerTest(unittest.TestCase):
    def test_single_translation_shape(self) -> None:
        backend = FakeBackend()
        status, body = handle_translate(backend, {"q": "water", "source": "en", "target": "har"})
        self.assertEqual(status, 200)
        self.assertEqual(body["translatedText"], "ውሃ")
        self.assertEqual(body["harar"]["direction"], "en-har")
        self.assertEqual(body["harar"]["targetScript"], "geez")
        self.assertEqual(backend.calls, [("water", "en", "har", None)])

    def test_script_is_forwarded(self) -> None:
        backend = FakeBackend()
        handle_translate(backend, {"q": "water", "source": "en", "target": "har", "script": "arabic"})
        self.assertEqual(backend.calls[0][3], "arabic")

    def test_roundtrip_defaults_off_and_is_forwarded_when_set(self) -> None:
        backend = FakeBackend()
        handle_translate(backend, {"q": "water", "source": "en", "target": "har"})
        handle_translate(
            backend, {"q": "water", "source": "en", "target": "har", "roundtrip": "true"}
        )
        self.assertEqual(backend.roundtrips, [False, True])

    def test_missing_target(self) -> None:
        status, body = handle_translate(FakeBackend(), {"q": "water"})
        self.assertEqual(status, 400)
        self.assertIn("target", body["error"])

    def test_missing_text(self) -> None:
        status, _ = handle_translate(FakeBackend(), {"target": "har"})
        self.assertEqual(status, 400)

    def test_empty_batch_item(self) -> None:
        status, _ = handle_translate(FakeBackend(), {"q": ["ok", " "], "target": "har"})
        self.assertEqual(status, 400)

    def test_batch_keeps_order(self) -> None:
        status, body = handle_translate(
            FakeBackend(), {"q": ["one", "two"], "source": "en", "target": "har"}
        )
        self.assertEqual(status, 200)
        self.assertEqual(body["translatedText"], ["ውሃ", "ውሃ"])
        self.assertEqual(len(body["harar"]), 2)

    def test_direction_error_is_400(self) -> None:
        status, body = handle_translate(
            FakeBackend(error=DirectionError("unsupported direction")),
            {"q": "x", "source": "har", "target": "am"},
        )
        self.assertEqual(status, 400)
        self.assertIn("unsupported", body["error"])

    def test_engine_error_is_502(self) -> None:
        status, body = handle_translate(
            FakeBackend(error=RuntimeError("no key")), {"q": "x", "target": "har"}
        )
        self.assertEqual(status, 502)
        self.assertIn("no key", body["error"])


class FeedbackHandlerTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "ledger.jsonl"

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_feedback_writes_to_injected_ledger(self) -> None:
        status, body = handle_feedback(
            {
                "input": "water",
                "action": "correct",
                "suggestion": "ውሃ",
                "source": "en",
                "target": "har",
            },
            feedback_fn=lambda **kw: submit_feedback(**kw, path=self.path),
        )
        self.assertEqual(status, 200)
        self.assertTrue(body["success"])
        self.assertTrue(self.path.exists())

    def test_feedback_validation_error_is_400(self) -> None:
        status, body = handle_feedback({"input": "water", "action": "correct"})
        self.assertEqual(status, 400)
        self.assertIn("suggested translation", body["error"])

    def test_suggest_alias_maps_upstream_fields(self) -> None:
        status, _ = handle_suggest(
            {"q": "water", "s": "ውሃ", "source": "en", "target": "har"},
            feedback_fn=lambda **kw: submit_feedback(**kw, path=self.path),
        )
        self.assertEqual(status, 200)
        self.assertIn('"action": "suggest"', self.path.read_text(encoding="utf-8"))

    def test_languages_lists_public_directions_only(self) -> None:
        status, body = handle_languages()
        self.assertEqual(status, 200)
        codes = {lang["code"] for lang in body["languages"]}
        self.assertEqual(codes, {"en", "am", "har"})
        directions = {d["direction"] for d in body["directions"]}
        self.assertEqual(directions, {"en-har", "am-har", "har-en"})


if __name__ == "__main__":
    unittest.main()
