"""Engine tests that need no model: round-trip opt-in, grammar focus, resources.

A fake completion function records the prompts and answers with valid JSON, so
these tests pin call counts and context selection rather than translation
quality.
"""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from harari_ctx.translate import (
    LexiconIndex,
    ParallelIndex,
    TranslationResources,
    grammar_slice,
    load_resources,
    translate,
)


def empty_resources() -> TranslationResources:
    return TranslationResources(lexicon=LexiconIndex([]), pairs=ParallelIndex([]), grammar={})


def reply(translation: str, script: str = "geez") -> dict:
    payload = {
        "translation": translation,
        "script": script,
        "back_translation": "house",
        "confidence": "low",
        "alternatives": [],
        "notes": "",
        "matched_terms": [],
    }
    return {"content": json.dumps(payload), "usage": {}, "seconds": 0.0}


class RoundtripTest(unittest.TestCase):
    def setUp(self) -> None:
        self.prompts: list[str] = []

    def complete(self, prompt, *, max_tokens=0, **_kwargs):
        self.prompts.append(prompt)
        if "DIRECTION: en-har" in prompt:
            return reply("ገር ሲን")
        return reply("house", script="latin")

    def test_roundtrip_is_off_by_default(self) -> None:
        result = translate(
            "house",
            "en-har",
            script="geez",
            complete_fn=self.complete,
            resources=empty_resources(),
        )
        self.assertEqual(len(self.prompts), 1)
        self.assertIsNone(result["roundtrip"])
        self.assertEqual(result["roundtrip_text"], "")

    def test_roundtrip_toggle_adds_one_reverse_call(self) -> None:
        result = translate(
            "house",
            "en-har",
            script="geez",
            complete_fn=self.complete,
            resources=empty_resources(),
            roundtrip=True,
        )
        self.assertEqual(len(self.prompts), 2)
        self.assertIn("DIRECTION: har-en", self.prompts[1])
        self.assertEqual(result["roundtrip"], 1.0)
        self.assertEqual(result["roundtrip_text"], "house")

    def test_no_roundtrip_when_translation_is_empty(self) -> None:
        def gap(prompt, *, max_tokens=0, **_kwargs):
            self.prompts.append(prompt)
            return reply("")

        result = translate(
            "house",
            "en-har",
            complete_fn=gap,
            resources=empty_resources(),
            roundtrip=True,
        )
        self.assertEqual(len(self.prompts), 1)
        self.assertIsNone(result["roundtrip"])


class GrammarFocusTest(unittest.TestCase):
    GRAMMAR = {
        "pronouns": [{"form": "an", "gloss": "I"}],
        "verbs": [
            {"form": "beya", "gloss": "eat"},
            {"form": "gidir", "gloss": "build"},
            {"form": "zäle", "gloss": "walk"},
        ],
        "nouns": [],
    }

    def test_matching_cell_is_kept_first(self) -> None:
        out = grammar_slice(self.GRAMMAR, max_verbs=1, focus=["build"])
        lines = out.splitlines()
        verb_lines = [line for line in lines if line.startswith("- ") and "more attested" not in line]
        self.assertEqual(len(verb_lines), 1)
        self.assertIn("gidir", verb_lines[0])

    def test_cap_is_reported(self) -> None:
        out = grammar_slice(self.GRAMMAR, max_verbs=2)
        self.assertIn("1 more attested cells omitted", out)


HOUSE = {
    "id": "gar asin",
    "headword": "gār asīn",
    "headwords": ["gar asin", "gār asīn"],
    "pos": "noun",
    "scripts": {
        "latin": [{"form": "gār asīn", "elected": True}],
        "geez": [{"form": "ገር ሲን", "elected": True}],
    },
    "senses": [{"gloss": "house", "normalized_gloss": "house"}],
}

POSSESSIVE_GRAMMAR = {
    "pronouns": [
        {"form": "-ziyu", "gloss": "their (possessive suffix)", "category": "possessive-suffix"},
    ]
}


def composition_resources(grammar=None) -> TranslationResources:
    return TranslationResources(
        lexicon=LexiconIndex([HOUSE]),
        pairs=ParallelIndex([]),
        grammar=grammar if grammar is not None else POSSESSIVE_GRAMMAR,
    )


def gap_complete(prompt, *, max_tokens=0, **_kwargs):
    """The model found nothing; composition is what gets tested."""
    return reply("")


class CompositionTest(unittest.TestCase):
    def test_attested_parts_compose_and_are_labelled(self) -> None:
        result = translate(
            "their house",
            "en-har",
            script="latin",
            complete_fn=gap_complete,
            resources=composition_resources(),
        )
        self.assertTrue(result["composed"])
        self.assertEqual(result["translation"], "gār asīnziyu")
        self.assertEqual(result["confidence"], "medium")
        self.assertIn("Composed from attested parts; not attested as a phrase.", result["notes"])
        self.assertEqual([p["role"] for p in result["parts"]], ["stem", "suffix"])
        stem, suffix = result["parts"]
        self.assertEqual(stem["surface"], "gār asīn")
        self.assertEqual(stem["lexeme_id"], "gar asin")
        self.assertEqual(stem["gloss"], "house")
        self.assertEqual(suffix["surface"], "-ziyu")
        self.assertEqual(suffix["gloss"], "their (possessive suffix)")
        self.assertIn("grammar reference", suffix["source"])

    def test_affix_without_requested_script_falls_back_to_latin(self) -> None:
        result = translate(
            "their house",
            "en-har",
            script="geez",
            complete_fn=gap_complete,
            resources=composition_resources(),
        )
        self.assertTrue(result["composed"])
        self.assertEqual(result["script"], "latin")
        self.assertEqual(result["translation"], "gār asīnziyu")
        self.assertIn("no shared surface in the requested geez script", result["notes"])

    def test_unknown_content_word_refuses_but_keeps_matched_parts(self) -> None:
        result = translate(
            "their spaceship",
            "en-har",
            script="latin",
            complete_fn=gap_complete,
            resources=composition_resources(),
        )
        self.assertFalse(result["composed"])
        self.assertEqual(result["translation"], "")
        self.assertEqual(result["confidence"], "low")
        self.assertIn("no lexeme for 'spaceship'", result["notes"])
        self.assertEqual([p["role"] for p in result["parts"]], ["suffix"])
        self.assertEqual(result["parts"][0]["surface"], "-ziyu")

    def test_unattested_possessive_degrades_instead_of_refusing(self) -> None:
        result = translate(
            "my house",
            "en-har",
            script="latin",
            complete_fn=gap_complete,
            resources=composition_resources(),
        )
        self.assertTrue(result["composed"])
        self.assertEqual(result["translation"], "gār asīn")
        self.assertIn("no attested possessive suffix for 'my'", result["notes"])
        self.assertIn("Best effort", result["notes"])
        self.assertEqual([p["role"] for p in result["parts"]], ["stem"])
        self.assertEqual(result["parts"][0]["surface"], "gār asīn")

    def test_known_word_plus_unknown_word_still_lists_the_known_part(self) -> None:
        result = translate(
            "house spaceship",
            "en-har",
            script="latin",
            complete_fn=gap_complete,
            resources=composition_resources(),
        )
        self.assertFalse(result["composed"])
        self.assertEqual(result["translation"], "")
        self.assertEqual([p["surface"] for p in result["parts"]], ["gār asīn"])


class ResourceCacheTest(unittest.TestCase):
    def test_same_paths_share_one_built_object(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            lexicon = base / "lexicon.jsonl"
            parallel = base / "parallel.jsonl"
            grammar = base / "grammar.json"
            lexicon.write_text('{"id": "x", "headword": "water", "senses": []}\n', encoding="utf-8")
            parallel.write_text("", encoding="utf-8")
            grammar.write_text("{}", encoding="utf-8")
            first = load_resources(lexicon, parallel, grammar)
            second = load_resources(lexicon, parallel, grammar)
            self.assertIs(first, second)


if __name__ == "__main__":
    unittest.main()
