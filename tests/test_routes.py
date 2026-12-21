"""Flask route tests, skipped when the web dependency is not installed.

The backend is fake and the ledger is temporary, so this never calls the model
or touches the repository's results/.
"""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from harar_web.backend import TranslationOutcome
from harar_web.feedback import submit_feedback
from harar_web.server import create_app

try:
    import flask  # noqa: F401

    HAVE_FLASK = True
except ImportError:  # pragma: no cover - depends on the machine
    HAVE_FLASK = False

RESULT = {
    "translation": "ውሃ",
    "script": "geez",
    "back_translation": "water",
    "confidence": "medium",
    "alternatives": ["ውሃ ቀዝሕ"],
    "notes": "fixture",
    "matched_terms": [],
    "model_confidence": "medium",
    "roundtrip": 0.5,
    "roundtrip_text": "water",
    "evidence": {},
}


class FakeBackend:
    def translate(self, text, source, target, *, script=None, roundtrip=False):
        used = "en" if source == "auto" else source
        return TranslationOutcome(
            result=dict(RESULT),
            source=used,
            target=target,
            direction=f"{used}-{target}",
            script=script or "geez",
        )


@unittest.skipUnless(HAVE_FLASK, "Flask is not installed")
class RoutesTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "ledger.jsonl"
        app = create_app(
            backend=FakeBackend(),
            feedback_fn=lambda **kw: submit_feedback(**kw, path=self.path),
        )
        app.testing = True
        self.client = app.test_client()

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_index_serves_the_harar_ui(self) -> None:
        response = self.client.get("/")
        try:
            self.assertEqual(response.status_code, 200)
            self.assertIn(b"translate.harar.dev", response.data)
            self.assertIn(b'id="roundtrip-toggle"', response.data)
            self.assertIn(b'id="cached-badge"', response.data)
            self.assertIn(b'id="composed-badge"', response.data)
            self.assertIn(b'id="evidence-details"', response.data)
        finally:
            response.close()

    def test_assets_are_served(self) -> None:
        css = self.client.get("/assets/harar.css")
        js = self.client.get("/assets/harar.js")
        try:
            self.assertEqual(css.status_code, 200)
            self.assertEqual(js.status_code, 200)
        finally:
            css.close()
            js.close()

    def test_health(self) -> None:
        response = self.client.get("/health")
        self.assertEqual(response.get_json(), {"status": "ok"})

    def test_translate_json(self) -> None:
        response = self.client.post(
            "/translate",
            json={"q": "water", "source": "en", "target": "har", "script": "latin"},
        )
        self.assertEqual(response.status_code, 200)
        body = response.get_json()
        self.assertEqual(body["translatedText"], "ውሃ")
        self.assertEqual(body["harar"]["direction"], "en-har")
        self.assertEqual(body["harar"]["targetScript"], "latin")

    def test_translate_form_post_keeps_upstream_contract(self) -> None:
        response = self.client.post(
            "/translate", data={"q": "water", "source": "en", "target": "har"}
        )
        self.assertEqual(response.status_code, 200)

    def test_feedback_endpoint(self) -> None:
        response = self.client.post(
            "/feedback",
            json={
                "input": "water",
                "action": "decline",
                "direction": "en-har",
                "engine": {"translatedText": "ውሃ"},
            },
        )
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.get_json()["success"])
        self.assertTrue(self.path.exists())

    def test_suggest_alias(self) -> None:
        response = self.client.post(
            "/suggest",
            data={"q": "water", "s": "ውሃ", "source": "en", "target": "har"},
        )
        self.assertEqual(response.status_code, 200)
        self.assertIn("suggest", self.path.read_text(encoding="utf-8"))

    def test_languages(self) -> None:
        body = self.client.get("/languages").get_json()
        self.assertEqual({lang["code"] for lang in body["languages"]}, {"en", "am", "har"})


if __name__ == "__main__":
    unittest.main()
