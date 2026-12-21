"""A small, author-made smoke set for basic English -> Harari phrases.

This is not a gold benchmark.  It is twenty short phrases with the content words
a reader would expect the engine to resolve, used to compare the composition
policy before and after the function-word layer.  The model is stubbed out (it
returns nothing), so the score describes the deterministic lexicon/composition
path only.

Pass criterion: the engine produced a non-empty supported or composed output,
every expected content word resolved to a matched lexeme, and any pinned lexeme
id is the one that matched.  A phrase that still fails is a finding, not a
reason to loosen the criterion.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field

from .translate import TranslationResources, load_resources, tokenize, translate

# script=latin: the grammar-reference forms are Latin transliterations, so this
# is the script where composed function words can actually be written.
EVAL_SCRIPT = "latin"

BASIC_PHRASES: list[dict] = [
    {"text": "hello", "expect": ["hello"]},
    {"text": "thank you", "expect": ["thank"]},
    {"text": "good morning", "expect": ["good", "morning"]},
    {"text": "how are you?", "expect": ["how"]},
    {"text": "where are you?", "expect": ["where"]},
    {"text": "what is your name?", "expect": ["what", "name"]},
    {"text": "my name is", "expect": ["name"]},
    {"text": "I want water", "expect": ["want", "water"]},
    {"text": "the house is big", "expect": ["house", "big"]},
    {"text": "what did he say?", "expect": ["what", "say"], "expect_ids": {"say": "baya"}},
    {"text": "she is my mother", "expect": ["mother"]},
    {"text": "we are hungry", "expect": ["hungry"]},
    {"text": "I am not a teacher", "expect": ["teacher"]},
    {"text": "come here", "expect": ["come", "here"]},
    {"text": "go home", "expect": ["go"]},
    {"text": "give me bread", "expect": ["give", "bread"]},
    {"text": "the water is cold", "expect": ["water", "cold"]},
    {"text": "I am hungry", "expect": ["hungry"]},
    {"text": "where is the water?", "expect": ["where", "water"]},
    {"text": "the bread is good", "expect": ["bread", "good"]},
]


def _gap_complete(prompt: str, *, max_tokens: int = 0, **_kwargs) -> dict:
    """A model that finds nothing, so composition is what gets measured."""
    payload = {
        "translation": "",
        "script": "geez",
        "back_translation": "",
        "confidence": "low",
        "alternatives": [],
        "notes": "eval stub: no model",
        "matched_terms": [],
    }
    return {"content": json.dumps(payload), "usage": {}, "seconds": 0.0}


@dataclass
class PhraseResult:
    text: str
    passed: bool
    translation: str
    missing: list[str] = field(default_factory=list)
    wrong_ids: list[str] = field(default_factory=list)
    terms: list[dict] = field(default_factory=list)
    gaps: list[str] = field(default_factory=list)
    notes: str = ""


def evaluate_phrase(
    resources: TranslationResources, phrase: dict, *, script: str = EVAL_SCRIPT
) -> PhraseResult:
    text = phrase["text"]
    result = translate(
        text,
        "en-har",
        script=script,
        complete_fn=_gap_complete,
        resources=resources,
    )
    terms = result.get("matched_terms") or []
    resolved: set[str] = set()
    ids_by_word: dict[str, set[str]] = {}
    for term in terms:
        word = term.get("term", "")
        resolved.add(word)
        resolved.update(tokenize(term.get("gloss") or ""))
        ids_by_word.setdefault(word, set()).add(term.get("lexeme_id", ""))
    missing = [w for w in phrase.get("expect") or [] if w not in resolved]
    wrong_ids = [
        f"{word} != {expected} (got {sorted(ids_by_word.get(word, []))})"
        for word, expected in (phrase.get("expect_ids") or {}).items()
        if expected not in ids_by_word.get(word, set())
    ]
    passed = bool(result.get("translation")) and not missing and not wrong_ids
    return PhraseResult(
        text=text,
        passed=passed,
        translation=result.get("translation") or "",
        missing=missing,
        wrong_ids=wrong_ids,
        terms=terms,
        gaps=result.get("gaps") or [],
        notes=result.get("notes") or "",
    )


def evaluate(
    resources: TranslationResources,
    phrases: list[dict] | None = None,
    *,
    script: str = EVAL_SCRIPT,
) -> list[PhraseResult]:
    return [evaluate_phrase(resources, p, script=script) for p in (phrases or BASIC_PHRASES)]


def summarize(results: list[PhraseResult]) -> dict:
    passed = sum(1 for r in results if r.passed)
    return {
        "phrases": len(results),
        "passed": passed,
        "failed": len(results) - passed,
        "pass_rate": round(passed / len(results), 3) if results else 0.0,
    }


def main() -> None:
    resources = load_resources()
    results = evaluate(resources)
    summary = summarize(results)
    print(
        f"basic phrases ({EVAL_SCRIPT}): {summary['passed']}/{summary['phrases']} pass "
        f"({summary['pass_rate']:.0%})"
    )
    for r in results:
        mark = "PASS" if r.passed else "FAIL"
        detail = ""
        if r.missing:
            detail += f" missing={r.missing}"
        if r.wrong_ids:
            detail += f" wrong={r.wrong_ids}"
        print(f"  {mark}  {r.text!r} -> {r.translation!r}{detail}")


if __name__ == "__main__":
    main()
