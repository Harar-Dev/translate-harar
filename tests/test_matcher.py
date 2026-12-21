"""Lexeme matching precedence: exact gloss, head gloss, substring."""
from __future__ import annotations

import unittest

from harari_ctx.translate import LexiconIndex


def rec(lexeme_id: str, headword: str, gloss: str, *, normalized=None, scripts=None) -> dict:
    sense = {"gloss": gloss}
    if normalized is not None:
        sense["normalized_gloss"] = normalized
    return {
        "id": lexeme_id,
        "headword": headword,
        "scripts": scripts or {"latin": [{"form": headword, "elected": True}]},
        "senses": [sense],
    }


class MatcherPrecedenceTest(unittest.TestCase):
    def best(self, records, token):
        return LexiconIndex(records).best_match(token, use_glosses=True, use_forms=False)

    def test_exact_gloss_beats_head_and_substring(self) -> None:
        records = [
            rec("exact", "zzz", "water"),
            rec("head", "aa", "water carrier"),
            rec("sub", "b", "fetch water"),
        ]
        self.assertEqual(self.best(records, "water")["lexeme_id"], "exact")

    def test_head_gloss_beats_substring(self) -> None:
        records = [
            rec("head", "aa", "river bank"),
            rec("sub", "b", "fetch river water"),
        ]
        self.assertEqual(self.best(records, "river")["lexeme_id"], "head")

    def test_say_resolves_to_the_verb_not_the_phrase(self) -> None:
        records = [
            rec("sahada lahada", "šahäda lähada", "say the", normalized="say"),
            rec("zut baya", "zuṭ baya", "'say \"no\"' (emphatically)."),
            rec("baya", "bāya", "say, name", normalized="say name"),
        ]
        match = self.best(records, "say")
        self.assertEqual(match["lexeme_id"], "baya")
        self.assertEqual(match["gloss"], "say, name")
        self.assertEqual(match["basis"], "head gloss")

    def test_normalized_field_cannot_establish_exact_equality(self) -> None:
        records = [
            rec("phrase", "aa bb", "say the", normalized="say"),
            rec("verb", "c", "say, name"),
        ]
        self.assertEqual(self.best(records, "say")["lexeme_id"], "verb")

    def test_script_coverage_breaks_a_tie(self) -> None:
        records = [
            rec("one-script", "abc", "cold", scripts={"latin": [{"form": "abc"}]}),
            rec(
                "three-scripts",
                "def",
                "cold",
                scripts={
                    "latin": [{"form": "def"}],
                    "geez": [{"form": "ደ"}],
                    "arabic": [{"form": "د"}],
                },
            ),
        ]
        self.assertEqual(self.best(records, "cold")["lexeme_id"], "three-scripts")


if __name__ == "__main__":
    unittest.main()
