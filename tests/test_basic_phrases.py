"""The basic-phrases smoke eval: criterion, counts and honest failures."""
from __future__ import annotations

import unittest

from harari_ctx.basic_phrases import (
    BASIC_PHRASES,
    evaluate,
    evaluate_phrase,
    summarize,
)
from harari_ctx.translate import LexiconIndex, ParallelIndex, TranslationResources


HOUSE = {
    "id": "gar asin",
    "headword": "gār asīn",
    "scripts": {"latin": [{"form": "gār asīn", "elected": True}]},
    "senses": [{"gloss": "house", "normalized_gloss": "house"}],
}

SAY = {
    "id": "baya",
    "headword": "bāya",
    "scripts": {"latin": [{"form": "bāya", "elected": True}]},
    "senses": [{"gloss": "say, name", "normalized_gloss": "say name"}],
}


def resources() -> TranslationResources:
    return TranslationResources(
        lexicon=LexiconIndex([HOUSE, SAY]),
        pairs=ParallelIndex([]),
        grammar={},
        function_words=None,
    )


class BasicPhraseEvalTest(unittest.TestCase):
    def test_the_smoke_set_has_twenty_phrases(self) -> None:
        self.assertEqual(len(BASIC_PHRASES), 20)

    def test_supported_phrase_passes(self) -> None:
        result = evaluate_phrase(resources(), {"text": "the house", "expect": ["house"]})
        self.assertTrue(result.passed)
        self.assertEqual(result.missing, [])
        self.assertIn("house", [t["term"] for t in result.terms])

    def test_unknown_content_word_fails(self) -> None:
        result = evaluate_phrase(resources(), {"text": "the spaceship", "expect": ["spaceship"]})
        self.assertFalse(result.passed)
        self.assertEqual(result.missing, ["spaceship"])

    def test_pinned_lexeme_id_is_enforced(self) -> None:
        phrase = {"text": "say", "expect": ["say"], "expect_ids": {"say": "baya"}}
        self.assertTrue(evaluate_phrase(resources(), phrase).passed)
        wrong = {"text": "say", "expect": ["say"], "expect_ids": {"say": "sahada lahada"}}
        result = evaluate_phrase(resources(), wrong)
        self.assertFalse(result.passed)
        self.assertTrue(result.wrong_ids)

    def test_summary_counts_pass_and_fail(self) -> None:
        phrases = [
            {"text": "house", "expect": ["house"]},
            {"text": "spaceship", "expect": ["spaceship"]},
        ]
        summary = summarize(evaluate(resources(), phrases))
        self.assertEqual(summary, {"phrases": 2, "passed": 1, "failed": 1, "pass_rate": 0.5})


if __name__ == "__main__":
    unittest.main()
