"""The policy ladder: content gaps refuse, function-word gaps degrade."""
from __future__ import annotations

import json
import unittest

from harari_ctx.function_words import FunctionWords
from harari_ctx.translate import (
    LexiconIndex,
    ParallelIndex,
    TranslationResources,
    translate,
)


SAY = {
    "id": "baya",
    "headword": "bāya",
    "scripts": {
        "latin": [{"form": "bāya", "elected": True}],
        "geez": [{"form": "ባያ", "elected": True}],
    },
    "senses": [{"gloss": "say, name", "normalized_gloss": "say name"}],
}

HOUSE = {
    "id": "gar asin",
    "headword": "gār asīn",
    "scripts": {"latin": [{"form": "gār asīn", "elected": True}]},
    "senses": [{"gloss": "house", "normalized_gloss": "house"}],
}

FUNCTION_WORDS = FunctionWords(
    {
        "words": [
            {
                "en": "he",
                "kind": "pronoun",
                "harari": "azo",
                "source": "grammar_reference.json pronouns[5] (he): p. 90; text line 4776",
            },
            {
                "en": "you",
                "kind": "pronoun",
                "candidates": ["akhakh", "akhash", "akhakhach"],
                "source": "grammar_reference.json pronouns[2], [3], [4]",
            },
        ],
        "gaps": {
            "did": "past-tense auxiliary: not attested; tense marker dropped",
        },
    }
)


def resources() -> TranslationResources:
    return TranslationResources(
        lexicon=LexiconIndex([SAY, HOUSE]),
        pairs=ParallelIndex([]),
        grammar={},
        function_words=FUNCTION_WORDS,
    )


def gap_complete(prompt, *, max_tokens=0, **_kwargs):
    payload = {
        "translation": "",
        "script": "geez",
        "back_translation": "",
        "confidence": "low",
        "alternatives": [],
        "notes": "stub",
        "matched_terms": [],
    }
    return {"content": json.dumps(payload), "usage": {}, "seconds": 0.0}


def run(text: str) -> dict:
    return translate(
        text,
        "en-har",
        script="latin",
        complete_fn=gap_complete,
        resources=resources(),
    )


class DegradePolicyTest(unittest.TestCase):
    def test_unmatched_auxiliary_degrades_and_is_labelled(self) -> None:
        result = run("did he say")
        self.assertTrue(result["composed"])
        self.assertEqual(result["translation"], "azo bāya")
        self.assertTrue(any("past-tense" in g for g in result["gaps"]))
        self.assertIn("Best effort; missing:", result["notes"])

    def test_unknown_content_word_still_refuses(self) -> None:
        result = run("did he spaceship")
        self.assertFalse(result["composed"])
        self.assertEqual(result["translation"], "")
        self.assertIn("no lexeme for 'spaceship'", result["notes"])
        self.assertIn("azo", [p["surface"] for p in result["parts"]])

    def test_nothing_to_render_refuses_with_the_gap_reason(self) -> None:
        result = run("did")
        self.assertFalse(result["composed"])
        self.assertEqual(result["translation"], "")
        self.assertIn("past-tense", result["notes"])

    def test_ambiguous_function_word_is_a_gap_not_a_guess(self) -> None:
        result = run("you house")
        self.assertTrue(result["composed"])
        self.assertEqual(result["translation"], "gār asīn")
        self.assertTrue(any("several attested forms" in g for g in result["gaps"]))

    def test_covered_function_word_is_part_of_the_composition(self) -> None:
        result = run("he house")
        self.assertTrue(result["composed"])
        self.assertEqual(result["translation"], "azo gār asīn")
        roles = [(p["role"], p["surface"]) for p in result["parts"]]
        self.assertEqual(roles, [("pronoun", "azo"), ("stem", "gār asīn")])


if __name__ == "__main__":
    unittest.main()
