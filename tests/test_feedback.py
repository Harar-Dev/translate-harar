"""Feedback ledger tests: validation plus append-only storage.

Each test writes to a temporary ledger, never to results/.
"""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from harar_web.feedback import FeedbackError, submit_feedback


class FeedbackTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "suggestions.jsonl"

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def records(self) -> list[dict]:
        return [json.loads(line) for line in self.path.read_text(encoding="utf-8").splitlines()]

    def test_correct_appends_full_record(self) -> None:
        record = submit_feedback(
            input_text="cold water",
            action="correct",
            suggestion="ውሃ ቀዝሕ",
            source="en",
            target="har",
            engine_output={"translatedText": "ውሃ"},
            path=self.path,
        )
        self.assertEqual(record["action"], "correct")
        self.assertEqual(record["direction"], "en-har")
        stored = self.records()
        self.assertEqual(len(stored), 1)
        self.assertEqual(stored[0]["suggestion"], "ውሃ ቀዝሕ")
        self.assertEqual(stored[0]["engine"], {"translatedText": "ውሃ"})
        self.assertIn("ts", stored[0])

    def test_decline_may_have_no_suggestion(self) -> None:
        submit_feedback(
            input_text="x", action="decline", direction="har-en", path=self.path
        )
        self.assertEqual(self.records()[0]["suggestion"], "")

    def test_correct_without_suggestion_is_rejected(self) -> None:
        with self.assertRaises(FeedbackError):
            submit_feedback(input_text="x", action="correct", direction="en-har", path=self.path)
        self.assertFalse(self.path.exists())

    def test_unknown_action_is_rejected(self) -> None:
        with self.assertRaises(FeedbackError):
            submit_feedback(input_text="x", action="rewrite", direction="en-har", path=self.path)

    def test_missing_input_is_rejected(self) -> None:
        with self.assertRaises(FeedbackError):
            submit_feedback(input_text=" ", action="decline", direction="en-har", path=self.path)

    def test_direction_can_be_derived_from_codes(self) -> None:
        record = submit_feedback(
            input_text="x", action="suggest", suggestion="y", source="am", target="har", path=self.path
        )
        self.assertEqual(record["direction"], "am-har")

    def test_missing_route_is_rejected(self) -> None:
        with self.assertRaises(FeedbackError):
            submit_feedback(input_text="x", action="decline", path=self.path)

    def test_internal_roundtrip_direction_is_not_public(self) -> None:
        with self.assertRaises(FeedbackError):
            submit_feedback(input_text="x", action="decline", direction="har-am", path=self.path)

    def test_ledger_is_append_only(self) -> None:
        submit_feedback(input_text="a", action="decline", direction="en-har", path=self.path)
        submit_feedback(input_text="b", action="decline", direction="en-har", path=self.path)
        self.assertEqual([r["input"] for r in self.records()], ["a", "b"])


if __name__ == "__main__":
    unittest.main()
