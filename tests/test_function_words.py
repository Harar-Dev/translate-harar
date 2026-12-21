"""Function-word layer: attested cells, source citations, longest match."""
from __future__ import annotations

import unittest

from harari_ctx.function_words import FunctionWords, load_function_words
from harari_ctx.translate import tokenize


class GrammarWordsDataTest(unittest.TestCase):
    def setUp(self) -> None:
        self.words = load_function_words()

    def test_pronoun_comes_from_the_grammar_reference(self) -> None:
        entry, length = self.words.match(["he"], 0)
        self.assertEqual(length, 1)
        self.assertEqual(entry.harari, "azo")
        self.assertIn("grammar_reference.json pronouns[5]", entry.source)
        self.assertIn("text line 4776", entry.source)

    def test_multiword_cell_wins_over_its_prefix(self) -> None:
        tokens = tokenize("I am not a teacher")
        entry, length = self.words.match(tokens, 0)
        self.assertEqual(entry.en, "I am not")
        self.assertEqual(entry.harari, "altegnum")
        self.assertEqual(length, 3)

    def test_ambiguous_pronoun_keeps_candidates_and_no_guess(self) -> None:
        entry, _ = self.words.match(["you"], 0)
        self.assertFalse(entry.resolved)
        self.assertEqual(entry.candidates, ("akhakh", "akhash", "akhakhach"))
        self.assertIn("pronouns[2]", entry.source)

    def test_gap_is_a_reason_not_a_form(self) -> None:
        self.assertIn("past-tense", self.words.gap_reason("did") or "")
        self.assertIsNone(self.words.gap_reason("he"))

    def test_every_entry_is_sourced_and_attested(self) -> None:
        for entry in self.words.entries:
            self.assertTrue(entry.source, entry.en)
            self.assertIn("grammar_reference.json", entry.source, entry.en)
            self.assertTrue(entry.harari or entry.candidates, entry.en)

    def test_empty_layer_is_safe(self) -> None:
        words = FunctionWords()
        self.assertIsNone(words.match(["he"], 0))
        self.assertIsNone(words.gap_reason("did"))


if __name__ == "__main__":
    unittest.main()
