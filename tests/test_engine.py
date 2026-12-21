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
