"""Whole-context translation for Harari, with honest confidence.

Why this shape: there is no trained Harari MT model.  The only defensible
engine we can build from the committed artifacts is retrieval plus reasoning:
find the lexicon entries and parallel examples that actually touch the input,
put them in one prompt with a small attested grammar slice, and make the model
answer in a strict schema.  Every part of that context is selected
deterministically, so a translation can always be traced back to the evidence
that produced it - and the confidence we publish is computed from that
evidence, not from the model's self-report.

Directions:
    en-har  English  -> Harari
    am-har  Amharic  -> Harari
    har-en  Harari   -> English

``har-am`` exists only internally as the round-trip leg of ``am-har`` (there is
no public Amharic-output mode).

Run as ``python -m harari_ctx.translate`` - subcommands ``translate``,
``eval`` and ``suggest``.  ``--eval N`` on the translate subcommand runs the
evaluation and writes ``results/translate_eval.json``.
"""
from __future__ import annotations

import argparse
import json
import random
import re
import sys
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import datetime, timezone
from functools import lru_cache
from pathlib import Path
from typing import Callable, Iterable

from .client import complete
from .function_words import DEFAULT_GRAMMAR_WORDS, FunctionWords, load_function_words
from .normalize import normalize

# ---------------------------------------------------------------------------
# Paths and constants
# ---------------------------------------------------------------------------

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_LEXICON = ROOT / "exports" / "lexicon.jsonl"
DEFAULT_PARALLEL = ROOT / "results" / "parallel_corpus.jsonl"
DEFAULT_GRAMMAR = ROOT / "results" / "grammar_reference.json"
DEFAULT_SUGGESTIONS = ROOT / "results" / "translate_suggestions.jsonl"
DEFAULT_EVAL = ROOT / "results" / "translate_eval.json"

# Documented evaluation sample: random.Random(EVAL_SEED).sample over the
# eligible pairs, sorted first so the draw does not depend on file order.
EVAL_SEED = 13

MAX_EXAMPLES = 12
MAX_TERMS = 40
MAX_ALTERNATIVES = 3
MAX_FORM_POSTINGS = 40
MAX_GLOSS_PER_TOKEN = 4
# best_match ranks postings itself, so it must see more than the prompt's cap:
# a common gloss word can otherwise push the real head lexeme out of the list.
MAX_MATCH_POSTINGS = 48

ALLOWED_SCRIPTS = ("geez", "latin", "arabic")
CONFIDENCE_LEVELS = ("high", "medium", "low")

DIRECTIONS = ("en-har", "am-har", "har-en")
_INTERNAL_DIRECTIONS = ("har-am",)
_ALL_DIRECTIONS = DIRECTIONS + _INTERNAL_DIRECTIONS

SOURCE_LANG = {"en-har": "en", "am-har": "am", "har-en": "har", "har-am": "har"}
TARGET_LANG = {"en-har": "har", "am-har": "har", "har-en": "en", "har-am": "am"}
TARGET_SCRIPT = {"en-har": "geez", "am-har": "geez", "har-en": "latin", "har-am": "geez"}
REVERSE_DIRECTION = {"en-har": "har-en", "am-har": "har-am", "har-en": "en-har", "har-am": "am-har"}
LANG_NAME = {"en": "English", "am": "Amharic", "har": "Harari"}

# Function words carry no lexical evidence and match thousands of glosses.
STOPWORDS = frozenset(
    """
    a an the of to in on at and or is are was were be been being for with by
    from that this these those it its as he she they them we you i his her
    their our your not no but if then than so do does did done have has had
    will would can could should may might must about into over under more
    most very also only just such same other any all some each
    """.split()
)

# Amharic function words and common bound syllables seen in glosses.
STOPWORDS = STOPWORDS | frozenset(
    "የ ና በ ለ ከ ነው ናት ናቸው አንድ ወደ ላይ ውስጥ ጋር ም ስ ት ን ው ዊ ዋ".split()
)

_TOKEN_RE = re.compile(r"[^\s]+", re.UNICODE)
_ETHIOPIC_RE = re.compile(r"[\u1200-\u137F]")
_ARABIC_RE = re.compile(r"[\u0600-\u06FF]")
_LATIN_RE = re.compile(r"[A-Za-z]")
_EDGE_PUNCT = ".,;:!?()[]{}\"'“”‘’…።፣፤፥፦-"
_APOSTROPHES = str.maketrans("", "", "'’‘`´")

# Composition only knows function words whose Harari counterpart is actually
# listed in the grammar reference.  Anything else is a reason to refuse, not a
# reason to silently drop meaning.
_ARTICLE_TOKENS = frozenset({"a", "an", "the"})
# Closed-class words that are neither content nor in the grammar layer: an
# unmatched one is a labelled gap, not a reason to refuse.
_QUESTION_WORDS = frozenset(
    {"what", "who", "whom", "whose", "where", "when", "which", "why", "how"}
)
# Object and reflexive pronouns are function words too; the grammar reference
# only attests subject and possessive pronouns, so an unmatched one is a gap.
_EXTRA_FUNCTION_WORDS = frozenset(
    {
        "me", "him", "us", "mine", "yours", "hers", "ours", "theirs",
        "myself", "yourself", "himself", "herself", "itself", "ourselves",
        "yourselves", "themselves",
    }
)
_FUNCTION_WORDS = STOPWORDS | _QUESTION_WORDS | _EXTRA_FUNCTION_WORDS
_POSSESSIVE_TOKENS = {
    "my": "my",
    "our": "our",
    "your": "your",
    "his": "his",
    "her": "her",
    "their": "their",
    "its": "its",
    "one's": "one's",
}
_AFFIX_SECTIONS = ("pronouns", "nouns", "honorifics", "affixes")


def _normalize_key(value: str) -> str:
    """normalize() plus ASCII apostrophe folding.

    The lexicon writes the glottal stop as ʼ / ʾ / ʔ (which normalize() drops)
    but some sources use a plain ASCII apostrophe (which it keeps).  Removing
    all of them makes the two spellings meet without touching normalize.py.
    """
    return normalize((value or "").translate(_APOSTROPHES))


def tokenize(text: str) -> list[str]:
    """Normalized tokens; apostrophes and diacritics fold through _normalize_key."""
    out: list[str] = []
    for raw in _TOKEN_RE.findall(text or ""):
        raw = raw.strip(_EDGE_PUNCT)
        tok = _normalize_key(raw)
        if tok:
            out.append(tok)
    return out


def _script_of(text: str) -> str:
    """Cheap script sanity check for the parallel side (lang labels can drift)."""
    latin = len(_LATIN_RE.findall(text or ""))
    ethiopic = len(_ETHIOPIC_RE.findall(text or ""))
    if latin > ethiopic:
        return "latin"
    if ethiopic > latin:
        return "ethiopic"
    return "other"


def jaccard(a: Iterable[str], b: Iterable[str]) -> float:
    """Token-set overlap used to rank parallel examples."""
    sa, sb = set(a), set(b)
    if not sa or not sb:
        return 0.0
    return len(sa & sb) / len(sa | sb)


def char_ngrams(text: str, n: int) -> Counter:
    s = " ".join(_normalize_key(text).split())
    if not s:
        return Counter()
    return Counter(s[i : i + n] for i in range(max(0, len(s) - n + 1)))


def chrf(hypothesis: str, reference: str, *, max_n: int = 3, beta: float = 2.0) -> float:
    """Small chrF-like char n-gram F-score, averaged over n = 1..max_n.

    Why char n-grams: Harari spelling varies across sources, so word-level
    overlap is too brittle; character n-grams still give partial credit when
    only a diacritic or a suffix differs.  beta=2 weights recall, as chrF does,
    because dropping reference material is the worse failure for a translation.
    """
    if not hypothesis and not reference:
        return 1.0
    if not hypothesis or not reference:
        return 0.0
    scores: list[float] = []
    for n in range(1, max_n + 1):
        h, r = char_ngrams(hypothesis, n), char_ngrams(reference, n)
        total_h, total_r = sum(h.values()), sum(r.values())
        matches = sum((h & r).values())
        if not total_h or not total_r:
            scores.append(1.0 if total_h == total_r else 0.0)
            continue
        precision = matches / total_h
        recall = matches / total_r
        if precision + recall == 0:
            scores.append(0.0)
            continue
        b2 = beta * beta
        scores.append((1 + b2) * precision * recall / (b2 * precision + recall))
    return sum(scores) / len(scores)


def derive_confidence(term_coverage: float, roundtrip: float, example_score: float) -> str:
    """Publish confidence from evidence a reader can inspect.

    term_coverage  - share of the input's content tokens found in the lexicon
    roundtrip      - chrF between the input and its back-translation
    example_score  - best Jaccard overlap with a parallel pair

    A translation with no evidence is never "high" just because the model says
    so; the model's own label is kept separately as ``model_confidence``.
    """
    if (term_coverage >= 0.6 and roundtrip >= 0.55) or (
        example_score >= 0.7 and roundtrip >= 0.55
    ):
        return "high"
    if term_coverage >= 0.3 or example_score >= 0.4 or roundtrip >= 0.4:
        return "medium"
    return "low"


# ---------------------------------------------------------------------------
# Composition from attested parts
# ---------------------------------------------------------------------------


def _surface_script(value: str) -> str:
    """Which script a surface string is written in (best effort)."""
    if _ETHIOPIC_RE.search(value or ""):
        return "geez"
    if _ARABIC_RE.search(value or ""):
        return "arabic"
    return "latin"


def _script_form(scripts: dict, script: str) -> str:
    group = (scripts or {}).get(script) or []
    if not group:
        return ""
    elected = [item for item in group if item.get("elected")]
    return (elected or group)[0].get("form") or ""


def _lexeme_surface(rec: dict, script: str) -> str:
    """The lexeme's own spelling in ``script``; empty when it has none.

    No transliteration and no cross-script fallback: mixing a Ge'ez stem with a
    Latin affix would be a form nobody attested.
    """
    headword = rec.get("headword") or ""
    if script == "latin" and headword and _surface_script(headword) == "latin":
        return headword
    form = _script_form(rec.get("scripts") or {}, script)
    if form:
        return form
    if headword and _surface_script(headword) == script:
        return headword
    return ""


def _display_surface(rec: dict, script: str) -> str:
    """Best available spelling for showing a matched part, even on refusal."""
    return (
        _lexeme_surface(rec, script)
        or rec.get("headword")
        or _first_script_form(rec.get("scripts") or {}, "latin")
    )


def _affix_entries(grammar: dict) -> list[dict]:
    """Every affix the grammar reference (or a segmentation inventory) lists."""
    entries: list[dict] = []
    for section in _AFFIX_SECTIONS:
        for row in grammar.get(section) or []:
            if not isinstance(row, dict) or not row.get("form"):
                continue
            entries.append(
                {
                    "form": row["form"],
                    "gloss": row.get("gloss") or "",
                    "category": row.get("category") or "",
                    "scripts": row.get("scripts") or {},
                    "section": section,
                    "confidence": row.get("confidence"),
                    "evidence": row.get("evidence") or {},
                }
            )
    return entries


def _possessive_affixes(grammar: dict, word: str) -> list[dict]:
    found: list[dict] = []
    for affix in _affix_entries(grammar):
        gloss = affix["gloss"].lower()
        category = affix["category"].lower()
        if "possessive" not in category and "possessive" not in gloss:
            continue
        if gloss == word or gloss.startswith(f"{word} (") or gloss.startswith(f"{word} "):
            found.append(affix)
    return found


def _affix_surface(affix: dict, script: str) -> str:
    form = _script_form(affix.get("scripts") or {}, script) or affix.get("form") or ""
    if not form or _surface_script(form) != script:
        return ""
    return form


def _affix_source(affix: dict) -> str:
    if affix.get("source"):
        return affix["source"]
    if affix.get("section") == "affixes":
        return "segmentation inventory"
    source = f"grammar reference: {affix.get('section')}"
    if affix.get("category"):
        source += f" / {affix['category']}"
    return source


def _part(
    surface: str,
    gloss: str,
    role: str,
    *,
    lexeme_id: str = "",
    source: str = "",
) -> dict:
    return {
        "surface": surface,
        "lexeme_id": lexeme_id,
        "gloss": gloss,
        "role": role,
        "source": source,
    }


def _part_role(affix: dict) -> str:
    category = (affix.get("category") or "").lower()
    form = affix.get("form") or ""
    if "prefix" in category or (form and not form.startswith("-")):
        return "prefix"
    if "particle" in category:
        return "particle"
    return "suffix"


def compose_translation(
    text: str,
    direction: str,
    context: dict,
    resources: TranslationResources,
    *,
    script: str,
) -> dict:
    """Compose a labelled translation from matched lexemes + attested affixes.

    This is policy rung (b): it runs only after the model produced no
    translation, and it never invents a surface.  Every piece is either a
    lexicon match or an affix listed by the grammar reference / segmentation
    inventory.  When any piece is missing the result is still a refusal, but
    the pieces that did match are returned for display.
    """
    if TARGET_LANG[direction] != "har":
        return {
            "composed": False,
            "translation": "",
            "script": script,
            "confidence": "low",
            "parts": [],
            "matched_terms": [],
            "notes": "Composition into English is not implemented; no attested parts were combined.",
        }

    tokens = context.get("tokens") or tokenize(text)
    source_lang = SOURCE_LANG[direction]
    function_words = resources.function_words
    stems: list[tuple[str, dict]] = []
    affixes: list[tuple[str, dict]] = []
    pieces: list[dict] = []
    problems: list[str] = []
    gaps: list[str] = []

    def add_function(entry) -> None:
        if entry.harari:
            pieces.append({"kind": "function", "entry": entry})
        elif entry.candidates:
            forms = ", ".join(entry.candidates)
            gaps.append(
                f"'{entry.en}' has several attested forms ({forms}); "
                "person, gender or agreement is not resolved"
            )
        else:
            gaps.append(f"'{entry.en}' has no attested Harari form")

    i = 0
    while i < len(tokens):
        tok = tokens[i]
        function = function_words.match(tokens, i) if function_words else None
        if function:
            entry, length = function
            if entry.role == "suffix" and entry.harari:
                # A possessive suffix still has to attach to a stem, so it goes
                # through the affix path rather than standing as a word.
                affixes.append(
                    (
                        tok,
                        {
                            "form": entry.harari,
                            "gloss": f"{entry.en} (possessive suffix)",
                            "category": "possessive-suffix",
                            "scripts": {},
                            "section": "function words",
                            "source": entry.source,
                        },
                    )
                )
            else:
                add_function(entry)
            i += length
            continue
        if tok in _ARTICLE_TOKENS:
            reason = function_words.gap_reason(tok) if function_words else None
            gaps.append(reason or f"article '{tok}' is not attested; omitted")
            i += 1
            continue
        if tok in _POSSESSIVE_TOKENS:
            found = _possessive_affixes(resources.grammar, _POSSESSIVE_TOKENS[tok])
            if len(found) == 1:
                affixes.append((tok, found[0]))
            elif not found:
                reason = function_words.gap_reason(tok) if function_words else None
                gaps.append(reason or f"no attested possessive suffix for '{tok}'")
            else:
                forms = ", ".join(a["form"] for a in found)
                gaps.append(f"'{tok}' has several attested possessive suffixes ({forms})")
            i += 1
            continue
        match = resources.lexicon.best_match(
            tok,
            use_glosses=source_lang != "har",
            use_forms=source_lang == "har",
        )
        if match:
            stems.append((tok, match))
            pieces.append({"kind": "stem", "token": tok, "match": match})
        else:
            reason = function_words.gap_reason(tok) if function_words else None
            if reason:
                gaps.append(reason)
            elif tok in _FUNCTION_WORDS:
                gaps.append(f"'{tok}' is a function word with no attested Harari form")
            else:
                problems.append(f"no lexeme for '{tok}'")
        i += 1

    # Partial parts are useful even on refusal: they show exactly what was
    # recognised before the gap.
    partial: list[dict] = []
    for piece in pieces:
        if piece["kind"] == "stem":
            tok, match = piece["token"], piece["match"]
            partial.append(
                _part(
                    _display_surface(match["record"], script),
                    match["gloss"] or tok,
                    "stem",
                    lexeme_id=match["lexeme_id"],
                    source="lexicon",
                )
            )
        else:
            entry = piece["entry"]
            partial.append(
                _part(
                    entry.harari,
                    entry.en,
                    entry.kind,
                    source=entry.source,
                )
            )
    for tok, affix in affixes:
        partial.append(
            _part(
                affix["form"],
                affix["gloss"] or tok,
                _part_role(affix),
                source=_affix_source(affix),
            )
        )

    def refusal() -> dict:
        detail = "; ".join(problems) if problems else "the needed morphology is not attested"
        if gaps:
            detail += ". Missing: " + "; ".join(gaps)
        parts_note = ""
        if partial:
            parts_note = " Matched parts: " + ", ".join(
                f"{p['surface']} ({p['gloss']})" for p in partial
            ) + "."
        return {
            "composed": False,
            "translation": "",
            "script": script,
            "confidence": "low",
            "parts": partial,
            "matched_terms": [
                {
                    "term": tok,
                    "lexeme_id": m["lexeme_id"],
                    "gloss": m["gloss"],
                }
                for tok, m in stems
            ],
            "gaps": gaps,
            "notes": f"No supported translation yet: {detail}.{parts_note}",
        }

    if problems or not pieces or len(affixes) > 1:
        if len(affixes) > 1 and not problems:
            problems.append("more than one affix would need an attested order")
        return refusal()

    affix = affixes[0][1] if affixes else None
    affix_word = affixes[0][0] if affixes else ""

    # Every surface in the answer must use one script.  Prefer the requested
    # one; otherwise try the other scripts rather than mixing a Ge'ez stem with
    # a Latin affix.  Grammar-reference forms are Latin transliterations, so a
    # phrase with a function word usually settles on Latin.
    def piece_surface(piece: dict, candidate: str) -> str:
        if piece["kind"] == "stem":
            return _lexeme_surface(piece["match"]["record"], candidate)
        form = piece["entry"].harari
        return form if _surface_script(form) == candidate else ""

    def surfaces_for(candidate: str) -> tuple[list[str], str]:
        return (
            [piece_surface(p, candidate) for p in pieces],
            _affix_surface(affix, candidate) if affix else "",
        )

    def complete(word_surfaces: list[str], affix_surface: str) -> bool:
        return bool(word_surfaces) and all(word_surfaces) and (
            affix is None or bool(affix_surface)
        )

    script_out = script
    word_surfaces, affix_surface = surfaces_for(script_out)
    if not complete(word_surfaces, affix_surface):
        for candidate in ("latin", "geez", "arabic"):
            if candidate == script:
                continue
            word_surfaces, affix_surface = surfaces_for(candidate)
            if complete(word_surfaces, affix_surface):
                script_out = candidate
                break
        else:
            problems.append("the matched parts have no shared script")
            return refusal()

    parts: list[dict] = []
    for piece, surface in zip(pieces, word_surfaces):
        if piece["kind"] == "stem":
            match = piece["match"]
            parts.append(
                _part(
                    surface,
                    match["gloss"] or piece["token"],
                    "stem",
                    lexeme_id=match["lexeme_id"],
                    source="lexicon",
                )
            )
        else:
            entry = piece["entry"]
            parts.append(
                _part(surface, entry.en, entry.kind, source=entry.source)
            )

    if affix is not None:
        role = _part_role(affix)
        affix_part = _part(
            affix_surface,
            affix["gloss"] or affix_word,
            role,
            source=_affix_source(affix),
        )
        if role == "prefix":
            word_surfaces[0] = affix_surface.rstrip("-") + word_surfaces[0]
            parts.insert(0, affix_part)
        elif role == "particle":
            word_surfaces.append(affix_surface)
            parts.append(affix_part)
        else:
            # A suffix belongs to the last stem (the head in the input order).
            head_index = max(
                (i for i, p in enumerate(pieces) if p["kind"] == "stem"),
                default=len(word_surfaces) - 1,
            )
            word_surfaces[head_index] += affix_surface.lstrip("-")
            parts.append(affix_part)
    translation = " ".join(word_surfaces)

    single = len(stems) == 1
    confidence = (
        "medium" if single and not gaps and stems[0][1]["score"] >= 2.5 else "low"
    )
    evidence = "; ".join(
        f"{m['basis']} for '{tok}' ({m['lexeme_id']})" for tok, m in stems
    )
    if affix:
        evidence += f"; {_affix_source(affix)} {affix['form']} ({affix['gloss']})"
    note = "Composed from attested parts; not attested as a phrase. "
    if gaps:
        note += "Best effort; missing: " + "; ".join(gaps) + ". "
    note += f"{confidence} confidence: {evidence or 'function words only'}."
    if len(pieces) > 1:
        note += " Word order follows the input and is not attested."
    if script_out != script:
        note += (
            f" Shown in {script_out} because the matched parts have no shared "
            f"surface in the requested {script} script."
        )
    return {
        "composed": True,
        "translation": translation,
        "script": script_out,
        "confidence": confidence,
        "parts": parts,
        "matched_terms": [
            {"term": tok, "lexeme_id": m["lexeme_id"], "gloss": m["gloss"]}
            for tok, m in stems
        ],
        "gaps": gaps,
        "notes": note,
    }


# ---------------------------------------------------------------------------
# Resources
# ---------------------------------------------------------------------------


def _read_jsonl(path: str | Path) -> list[dict]:
    rows: list[dict] = []
    with Path(path).open(encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if line:
                rows.append(json.loads(line))
    return rows


@lru_cache(maxsize=8)
def _lexicon_records(path: str) -> tuple[dict, ...]:
    return tuple(_read_jsonl(path))


@lru_cache(maxsize=8)
def _parallel_records(path: str) -> tuple[dict, ...]:
    return tuple(_read_jsonl(path))


@lru_cache(maxsize=8)
def _grammar_data(path: str) -> dict:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def _form_variants(value: str | None) -> set[str]:
    """Index a spelling under its normalized form, a trimmed form and tokens.

    Headwords in this lexicon are sometimes affixes (``-al``) and sometimes
    multiword (``gārā abāt``), so matching only the exact normalized string
    would miss both cases.
    """
    n = _normalize_key(value or "")
    if not n:
        return set()
    out = {n}
    trimmed = n.strip("-()[]{} ")
    if trimmed:
        out.add(trimmed)
    out.update(tokenize(n))
    return out


class LexiconIndex:
    """Normalized spelling -> lexeme record, plus a gloss-token index.

    The gloss index is only consulted for English/Amharic input: for en-har and
    am-har the input is not Harari, so its words can only meet a lexeme through
    the gloss.  For har-en the Harari side is matched against spellings, which
    keeps the lookup honest.
    """

    def __init__(self, records: Iterable[dict]):
        self.records = list(records)
        form_postings: dict[str, set[int]] = defaultdict(set)
        gloss_postings: dict[str, set[int]] = defaultdict(set)
        exact_gloss: dict[str, set[int]] = defaultdict(set)
        for i, rec in enumerate(self.records):
            for form in self._forms(rec):
                form_postings[form].add(i)
            for gloss in self._glosses(rec):
                n = _normalize_key(gloss)
                if n:
                    exact_gloss[n].add(i)
                for tok in tokenize(gloss):
                    if tok not in STOPWORDS:
                        gloss_postings[tok].add(i)
        self.by_form = {k: tuple(sorted(v)) for k, v in form_postings.items()}
        # Exact gloss matches come first; a common word like "water" has dozens
        # of loose gloss hits but only a few lexemes actually glossed "water".
        self.by_gloss = {
            k: tuple(sorted(v, key=lambda i: (i not in exact_gloss.get(k, set()), i)))
            for k, v in gloss_postings.items()
        }

    @staticmethod
    def _forms(rec: dict) -> set[str]:
        values: list[str | None] = [rec.get("headword")]
        values.extend(rec.get("headwords") or [])
        for group in (rec.get("scripts") or {}).values():
            for item in group or []:
                values.append(item.get("form"))
                values.extend(item.get("attested") or [])
        out: set[str] = set()
        for value in values:
            out |= _form_variants(value)
        return out

    @staticmethod
    def _glosses(rec: dict) -> Iterable[str]:
        for sense in rec.get("senses") or []:
            for key in ("canonical_gloss", "normalized_gloss", "gloss"):
                if sense.get(key):
                    yield sense[key]

    @staticmethod
    def first_gloss(rec: dict) -> str:
        senses = rec.get("senses") or []
        if not senses:
            return ""
        s = senses[0]
        return s.get("canonical_gloss") or s.get("gloss") or s.get("normalized_gloss") or ""

    def _postings(
        self, tok: str, *, use_glosses: bool, skip_stopwords: bool
    ) -> list[tuple[int, float]]:
        out: list[tuple[int, float]] = []
        if not (skip_stopwords and tok in STOPWORDS):
            for i in self.by_form.get(tok, ())[:MAX_FORM_POSTINGS]:
                out.append((i, 1.0))
        if use_glosses and tok not in STOPWORDS:
            for i in self.by_gloss.get(tok, ())[:MAX_GLOSS_PER_TOKEN]:
                out.append((i, 0.5))
        return out

    def match_terms(
        self,
        tokens: Iterable[str],
        *,
        use_glosses: bool,
        skip_stopwords: bool = False,
        limit: int = MAX_TERMS,
    ) -> list[dict]:
        ranked: dict[int, dict] = {}
        for tok in tokens:
            for i, weight in self._postings(
                tok, use_glosses=use_glosses, skip_stopwords=skip_stopwords
            ):
                item = ranked.setdefault(i, {"tokens": [], "score": 0.0})
                if tok not in item["tokens"]:
                    item["tokens"].append(tok)
                item["score"] += weight
        ordered = sorted(ranked.items(), key=lambda kv: (-kv[1]["score"], kv[0]))[:limit]
        terms: list[dict] = []
        for i, item in ordered:
            rec = self.records[i]
            scripts = rec.get("scripts") or {}
            terms.append(
                {
                    "term": " ".join(item["tokens"]),
                    "lexeme_id": rec.get("id", ""),
                    "gloss": self.first_gloss(rec),
                    "headword": rec.get("headword", ""),
                    "pos": rec.get("pos"),
                    "geez": _first_script_form(scripts, "geez"),
                    "arabic": _first_script_form(scripts, "arabic"),
                    "latin": _first_script_form(scripts, "latin"),
                    "score": round(item["score"], 3),
                }
            )
        return terms

    def covered_tokens(self, tokens: Iterable[str]) -> set[str]:
        """Tokens that exist as a lexicon spelling (used for reference coverage)."""
        return {tok for tok in tokens if tok in self.by_form}

    def lexeme_ids_for(self, tokens: Iterable[str]) -> set[str]:
        ids: set[str] = set()
        for tok in tokens:
            for i in self.by_form.get(tok, ())[:MAX_FORM_POSTINGS]:
                ids.add(self.records[i].get("id", ""))
        ids.discard("")
        return ids

    @staticmethod
    def _gloss_signal(rec: dict, token: str) -> tuple[float, str, str] | None:
        """Best gloss match for one token: (score, basis, matched gloss).

        Precedence is exact gloss, then head gloss, then a word inside a longer
        gloss.  ``normalized_gloss`` is a derived retrieval field and may have
        dropped words ("say the" is stored as "say"), so it can corroborate a
        head match but never establish exact equality - that is what made "say"
        resolve to the phrase "say the" instead of the verb bāya.
        """
        best: tuple[float, str, str] | None = None
        for sense_index, sense in enumerate(rec.get("senses") or []):
            for key, bonus in (
                ("canonical_gloss", 0.3),
                ("gloss", 0.2),
                ("normalized_gloss", -0.4),
            ):
                value = sense.get(key)
                if not value:
                    continue
                words = tokenize(value)
                n = " ".join(words)
                if not words:
                    continue
                if n == token and key != "normalized_gloss":
                    base, basis = 4.0, "exact gloss"
                elif words[0] == token:
                    base, basis = 3.0, "head gloss"
                    if n == token:
                        basis = "normalized gloss"
                elif token in words:
                    base, basis = 2.0, "gloss word"
                else:
                    continue
                score = base + bonus + (0.2 if sense_index == 0 else -0.1 * sense_index)
                if best is None or score > best[0]:
                    best = (score, basis, value)
        return best

    def best_match(
        self,
        token: str,
        *,
        use_glosses: bool,
        use_forms: bool = True,
    ) -> dict | None:
        """One deterministically chosen lexeme for ``token``.

        Why a score instead of the first posting: a gloss word like "house"
        matches dozens of compounds, but only a few lexemes are actually
        glossed "house".  Exact gloss beats head gloss beats a word found inside
        a longer gloss; an attested spelling beats all.  Ties prefer the
        shortest headword, then lexicon order, so a basic lexeme wins over a
        compound and the choice is reproducible.
        """
        candidates: list[tuple[float, int, str, str]] = []
        if use_forms:
            for i in self.by_form.get(token, ())[:MAX_FORM_POSTINGS]:
                candidates.append((5.0, i, "attested spelling", self.first_gloss(self.records[i])))
        if use_glosses:
            for i in self.by_gloss.get(token, ())[:MAX_MATCH_POSTINGS]:
                signal = self._gloss_signal(self.records[i], token)
                if signal:
                    score, basis, gloss = signal
                    candidates.append((score, i, basis, gloss))
        if not candidates:
            return None

        def rank(candidate: tuple[float, int, str, str]) -> tuple:
            score, i, _, _ = candidate
            rec = self.records[i]
            headword = rec.get("headword") or ""
            # On a score tie, prefer the lexeme that has surfaces in more
            # scripts: it can actually be rendered in the requested one.
            script_coverage = sum(1 for group in (rec.get("scripts") or {}).values() if group)
            return (-score, -script_coverage, len(headword.split()), len(headword), i)

        score, i, basis, gloss = sorted(candidates, key=rank)[0]
        rec = self.records[i]
        return {
            "record": rec,
            "lexeme_id": rec.get("id", ""),
            "gloss": gloss or self.first_gloss(rec),
            "score": score,
            "basis": basis,
        }


def _first_script_form(scripts: dict, script: str) -> str:
    group = scripts.get(script) or []
    return group[0].get("form", "") if group else ""


class ParallelIndex:
    """Parallel pairs with pre-tokenized sides for deterministic Jaccard ranking."""

    def __init__(self, records: Iterable[dict]):
        self.records = list(records)
        self._harari = [frozenset(tokenize(r.get("harari", ""))) for r in self.records]
        self._parallel = [frozenset(tokenize(r.get("parallel", ""))) for r in self.records]

    def rank(
        self,
        text: str,
        direction: str,
        limit: int = MAX_EXAMPLES,
        exclude: Iterable[int] = (),
    ) -> list[dict]:
        """Top pairs by token overlap with the side written in the input language.

        For X->Harari the input is the gloss side, so compare against it.  For
        Harari->X the input is the Harari side, and only pairs whose other side
        is in the target language are useful examples.
        """
        q = frozenset(tokenize(text))
        if not q:
            return []
        input_lang = SOURCE_LANG[direction]
        target_lang = TARGET_LANG[direction]
        skip = set(exclude)
        scored: list[tuple[float, int]] = []
        for i, rec in enumerate(self.records):
            if i in skip:
                continue
            if input_lang == "har":
                if rec.get("lang") != target_lang:
                    continue
                side = self._harari[i]
            else:
                if rec.get("lang") != input_lang:
                    continue
                side = self._parallel[i]
            score = jaccard(q, side)
            if score > 0:
                scored.append((score, i))
        scored.sort(key=lambda s: (-s[0], s[1]))
        examples: list[dict] = []
        for score, i in scored[:limit]:
            rec = self.records[i]
            examples.append(
                {
                    "score": round(score, 3),
                    "harari": rec.get("harari", ""),
                    "parallel": rec.get("parallel", ""),
                    "lang": rec.get("lang", ""),
                    "source": rec.get("source", ""),
                    "locator": rec.get("locator", ""),
                    "confidence": rec.get("confidence", ""),
                }
            )
        return examples


@dataclass(frozen=True)
class TranslationResources:
    lexicon: LexiconIndex
    pairs: ParallelIndex
    grammar: dict
    function_words: FunctionWords | None = None


@lru_cache(maxsize=4)
def _build_resources(
    lexicon_path: str,
    parallel_path: str,
    grammar_path: str,
    function_words_path: str,
) -> TranslationResources:
    return TranslationResources(
        lexicon=LexiconIndex(_lexicon_records(lexicon_path)),
        pairs=ParallelIndex(_parallel_records(parallel_path)),
        grammar=_grammar_data(grammar_path),
        function_words=load_function_words(function_words_path),
    )


def load_resources(
    lexicon_path: str | Path = DEFAULT_LEXICON,
    parallel_path: str | Path = DEFAULT_PARALLEL,
    grammar_path: str | Path = DEFAULT_GRAMMAR,
    function_words_path: str | Path = DEFAULT_GRAMMAR_WORDS,
) -> TranslationResources:
    """Load the committed artifacts once per path set.

    The indexes are the expensive part (the lexicon is tens of megabytes), so
    the whole ``TranslationResources`` object is cached, not just the raw JSONL
    records.  A process pays the build cost once and every later request reuses
    the read-only indexes.
    """
    return _build_resources(
        str(Path(lexicon_path)),
        str(Path(parallel_path)),
        str(Path(grammar_path)),
        str(Path(function_words_path)),
    )


# ---------------------------------------------------------------------------
# Context assembly
# ---------------------------------------------------------------------------


MAX_GRAMMAR_VERBS = 16


def grammar_slice(
    grammar: dict,
    *,
    max_verbs: int = MAX_GRAMMAR_VERBS,
    focus: Iterable[str] = (),
) -> str:
    """Compact, attested grammar: pronouns, a verb paradigm slice, the -it note.

    The verb paradigm is ranked against the input first: a cell whose form or
    gloss shares a token with what we are translating is kept before an
    unrelated one.  The slice used to be a fixed 48 cells, which made grammar
    more than half of every prompt regardless of the input; ranking keeps the
    part that can actually help and caps the rest.
    """
    lines: list[str] = []
    pronouns = grammar.get("pronouns") or []
    if pronouns:
        lines.append(
            "Pronouns: "
            + "; ".join(f"{r.get('form')} = {r.get('gloss')}" for r in pronouns)
        )
    verbs = grammar.get("verbs") or []
    if verbs:
        focus_tokens = {t for t in focus if t not in STOPWORDS}

        def relevance(pair: tuple[int, dict]) -> tuple[int, int]:
            index, row = pair
            text = f"{row.get('form') or ''} {row.get('gloss') or ''}"
            hits = len(set(tokenize(text)) & focus_tokens)
            return (-hits, index)

        ranked = sorted(enumerate(verbs), key=relevance)[:max_verbs]
        ranked.sort(key=lambda pair: pair[0])
        lines.append("Verb paradigm (attested):")
        for _, r in ranked:
            cat = f" [{r['category']}]" if r.get("category") else ""
            lines.append(f"- {r.get('form')} = {r.get('gloss')}{cat}")
        if len(verbs) > len(ranked):
            lines.append(f"- ... {len(verbs) - len(ranked)} more attested cells omitted")
    feminine = [
        r
        for r in grammar.get("nouns") or []
        if r.get("gender") == "f" or "-it" in str(r.get("form") or "")
    ]
    if feminine:
        examples = ", ".join(
            f"{r.get('form')} '{r.get('gloss')}'" for r in feminine[:4]
        )
        lines.append(f"Feminine note: -it / -t marks feminine nouns (e.g. {examples}).")
    return "\n".join(lines)


def assemble_context(
    text: str,
    direction: str,
    resources: TranslationResources | None = None,
    *,
    exclude_pairs: Iterable[int] = (),
) -> dict:
    """Select the evidence for one input: terms, examples, grammar, coverage.

    ``exclude_pairs`` lets evaluation hold a pair out of its own example pool;
    without it the nearest example would literally be the answer.
    """
    if direction not in _ALL_DIRECTIONS:
        raise ValueError(f"unsupported direction {direction!r}; expected one of {_ALL_DIRECTIONS}")
    res = resources or load_resources()
    tokens = tokenize(text)
    unique = list(dict.fromkeys(tokens))
    use_glosses = SOURCE_LANG[direction] != "har"
    terms = res.lexicon.match_terms(
        unique, use_glosses=use_glosses, skip_stopwords=use_glosses
    )
    examples = res.pairs.rank(text, direction, exclude=exclude_pairs)
    content = [t for t in unique if t not in STOPWORDS]
    matched = res.lexicon.covered_tokens(content)
    # Gloss matches count as evidence for non-Harari input too.
    if use_glosses:
        matched |= {t for t in content if res.lexicon.by_gloss.get(t)}
    coverage = len(matched) / len(content) if content else 0.0
    return {
        "direction": direction,
        "tokens": unique,
        "content_tokens": content,
        "matched_tokens": sorted(matched),
        "term_coverage": round(coverage, 4),
        "terms": terms,
        "examples": examples,
        "best_example_score": examples[0]["score"] if examples else 0.0,
        "grammar": grammar_slice(res.grammar, focus=unique),
    }


def _format_term(term: dict) -> str:
    bits = [f"- {term['term']} => {term['headword']}"]
    if term.get("geez"):
        bits.append(f"G:{term['geez']}")
    if term.get("arabic"):
        bits.append(f"A:{term['arabic']}")
    if term.get("latin"):
        bits.append(f"L:{term['latin']}")
    if term.get("pos"):
        bits.append(f"P:{term['pos']}")
    if term.get("gloss"):
        bits.append(f"D:{term['gloss']}")
    bits.append(f"(id:{term['lexeme_id']})")
    return " ".join(bits)


def _format_example(rank: int, ex: dict) -> str:
    lang = (ex.get("lang") or "").upper() or "??"
    return (
        f"[ex {rank} score={ex['score']:.3f}] HAR: {ex['harari']} "
        f"|| {lang}: {ex['parallel']}"
    )


_JSON_SHAPE = (
    '{"translation": "...", "script": "geez|latin|arabic", '
    '"back_translation": "...", "confidence": "high|medium|low", '
    '"alternatives": ["..."], "notes": "...", '
    '"matched_terms": [{"term": "...", "lexeme_id": "...", "gloss": "..."}]}'
)


def build_prompt(text: str, direction: str, context: dict, *, script: str = "geez") -> str:
    """One self-contained prompt: rules, evidence, strict output shape, input."""
    source = LANG_NAME[SOURCE_LANG[direction]]
    target = LANG_NAME[TARGET_LANG[direction]]
    terms = "\n".join(_format_term(t) for t in context["terms"]) or "(no lexicon term matched)"
    examples = (
        "\n".join(_format_example(i + 1, e) for i, e in enumerate(context["examples"]))
        or "(no parallel example shares a token with the input)"
    )
    return f"""You are a careful Harari translation engine. Translate from {source} to {target}.

DIRECTION: {direction}
PREFERRED SCRIPT FOR THE OUTPUT: {script}

Rules:
1. Use ONLY the lexicon terms, parallel examples and grammar below. Never invent a Harari form, and never copy a form that is not in the evidence.
2. Prefer spellings attested in the lexicon or examples; keep their diacritics exactly.
3. If the evidence cannot support a translation, leave "translation" empty and explain why in "notes". An honest gap is better than a guess.
4. "matched_terms" may only repeat terms from the LEXICON TERMS block, with their lexeme id.
5. "confidence" is your own estimate; the engine will derive the published confidence from evidence. Still answer high|medium|low.
6. "alternatives" holds at most {MAX_ALTERNATIVES} other supported renderings.
7. Reply with STRICT JSON only - no prose, no markdown code fence.

JSON shape:
{_JSON_SHAPE}

LEXICON TERMS (matched from the input):
{terms}

PARALLEL EXAMPLES (nearest by token overlap):
{examples}

GRAMMAR (attested only):
{context['grammar']}

INPUT ({source}):
{text}
"""


def _repair_prompt(original: str, error: str, previous: str) -> str:
    return f"""{original}

Your previous reply was not valid: {error}
Previous reply:
{previous[:4000]}

Reply again with ONLY the JSON object, using the exact shape above. Do not add prose or a code fence.
"""


# ---------------------------------------------------------------------------
# Reply parsing and validation
# ---------------------------------------------------------------------------

_REQUIRED_FIELDS = (
    "translation",
    "script",
    "back_translation",
    "confidence",
    "alternatives",
    "notes",
    "matched_terms",
)


def parse_json_object(content: str) -> dict:
    """Extract the first JSON object from a reply, tolerating a code fence."""
    s = (content or "").strip()
    if s.startswith("```"):
        s = re.sub(r"^```[a-zA-Z]*\s*", "", s)
        s = re.sub(r"\s*```$", "", s)
    start = s.find("{")
    if start < 0:
        raise ValueError("no JSON object in reply")
    try:
        obj, _ = json.JSONDecoder().raw_decode(s[start:])
    except json.JSONDecodeError as exc:
        raise ValueError(f"invalid JSON: {exc.msg}") from exc
    return obj


def validate_reply(
    content: str,
    *,
    allowed_scripts: Iterable[str] = ALLOWED_SCRIPTS,
    max_alternatives: int = MAX_ALTERNATIVES,
) -> dict:
    """Validate and clean one model reply; raise ValueError when unusable.

    The schema is a contract: missing fields, a non-string translation, an
    unknown script or confidence, or a malformed alternatives/matched_terms
    list all trigger the single retry rather than being silently repaired into
    something the model did not say.
    """
    allowed = tuple(allowed_scripts)
    data = parse_json_object(content)
    if not isinstance(data, dict):
        raise ValueError("reply is not a JSON object")
    missing = [k for k in _REQUIRED_FIELDS if k not in data]
    if missing:
        raise ValueError("missing fields: " + ", ".join(missing))
    if not isinstance(data["translation"], str):
        raise ValueError("translation must be a string")
    if data["script"] not in allowed:
        raise ValueError(f"script {data['script']!r} is not one of {allowed}")
    if data["confidence"] not in CONFIDENCE_LEVELS:
        raise ValueError(f"confidence {data['confidence']!r} is not one of {CONFIDENCE_LEVELS}")
    if not isinstance(data["back_translation"], str):
        raise ValueError("back_translation must be a string")
    if not isinstance(data["notes"], str):
        raise ValueError("notes must be a string")
    alternatives = data["alternatives"]
    if not isinstance(alternatives, list) or any(not isinstance(a, str) for a in alternatives):
        raise ValueError("alternatives must be a list of strings")
    matched = data["matched_terms"]
    if not isinstance(matched, list):
        raise ValueError("matched_terms must be a list")
    clean_matched: list[dict] = []
    for item in matched:
        if not isinstance(item, dict):
            raise ValueError("each matched_terms item must be an object")
        clean_matched.append(
            {
                "term": str(item.get("term", "")).strip(),
                "lexeme_id": str(item.get("lexeme_id", "")).strip(),
                "gloss": str(item.get("gloss", "")).strip(),
            }
        )
    clean = dict(data)
    clean["translation"] = data["translation"].strip()
    clean["back_translation"] = data["back_translation"].strip()
    clean["notes"] = data["notes"].strip()
    clean["alternatives"] = [a.strip() for a in alternatives if a.strip()][:max_alternatives]
    clean["matched_terms"] = clean_matched
    return clean


def _empty_result(script: str, note: str) -> dict:
    """An explicit failure - never a fabricated translation."""
    return {
        "translation": "",
        "script": script,
        "back_translation": "",
        "confidence": "low",
        "alternatives": [],
        "notes": note,
        "matched_terms": [],
    }


# ---------------------------------------------------------------------------
# Core translation
# ---------------------------------------------------------------------------


def _content(reply: object) -> str:
    if isinstance(reply, dict):
        value = reply.get("content")
        return "" if value is None else str(value)
    return "" if reply is None else str(reply)


def _translate_once(
    text: str,
    direction: str,
    *,
    script: str,
    complete_fn: Callable[..., dict],
    max_tokens: int,
    resources: TranslationResources,
    exclude_pairs: Iterable[int] = (),
) -> tuple[dict, dict]:
    context = assemble_context(text, direction, resources, exclude_pairs=exclude_pairs)
    prompt = build_prompt(text, direction, context, script=script)
    previous = ""
    error = "empty reply"
    for attempt in range(2):
        ask = prompt if attempt == 0 else _repair_prompt(prompt, error, previous)
        reply = complete_fn(ask, max_tokens=max_tokens)
        previous = _content(reply)
        try:
            return validate_reply(previous), context
        except ValueError as exc:
            error = str(exc)
    return _empty_result(script, f"engine error after retry: {error}"), context


def translate(
    text: str,
    direction: str,
    *,
    script: str = "geez",
    complete_fn: Callable[..., dict] = complete,
    max_tokens: int = 16000,
    resources: TranslationResources | None = None,
    exclude_pairs: Iterable[int] = (),
    roundtrip: bool = False,
) -> dict:
    """Translate one input and attach evidence-derived confidence + roundtrip.

    The round trip is a second request in the reverse direction.  It is opt-in
    (``roundtrip=True``) because it doubles the model work for a score that is
    evidence, not the translation itself.  When it does not run,
    ``roundtrip`` is ``None`` and the confidence cannot reach "high": the
    published level only reflects evidence that actually exists.
    """
    if direction not in _ALL_DIRECTIONS:
        raise ValueError(f"unsupported direction {direction!r}; expected one of {_ALL_DIRECTIONS}")
    if script not in ALLOWED_SCRIPTS:
        raise ValueError(f"script must be one of {ALLOWED_SCRIPTS}")
    if not (text or "").strip():
        result = _empty_result(script, "empty input")
        result.update({"roundtrip": None, "roundtrip_text": "", "model_confidence": "low",
                       "evidence": {"term_coverage": 0.0, "matched_tokens": [],
                                    "content_tokens": [], "best_example_score": 0.0,
                                    "examples": 0, "terms": 0}})
        return result
    res = resources or load_resources()
    data, context = _translate_once(
        text,
        direction,
        script=script,
        complete_fn=complete_fn,
        max_tokens=max_tokens,
        resources=res,
        exclude_pairs=exclude_pairs,
    )
    result = dict(data)
    result["model_confidence"] = data["confidence"]

    # Policy ladder: (a) the model found an attested example -> keep it.
    # (b) it produced nothing -> compose from matched lexemes + attested
    # morphology, clearly labelled.  (c) a piece is missing -> stay a refusal,
    # but keep the matched parts for display.
    if not result.get("translation"):
        composed = compose_translation(
            text, direction, context, res, script=script
        )
        result["composed"] = composed["composed"]
        result["parts"] = composed["parts"]
        result["gaps"] = composed.get("gaps", [])
        if composed["composed"]:
            result["translation"] = composed["translation"]
            result["script"] = composed["script"]
            result["confidence"] = composed["confidence"]
            result["notes"] = composed["notes"]
            result["matched_terms"] = composed["matched_terms"]
        else:
            result["notes"] = composed["notes"]
            if composed["matched_terms"]:
                result["matched_terms"] = composed["matched_terms"]
    else:
        result["composed"] = False
        result["parts"] = []

    roundtrip_score: float | None = None
    roundtrip_text = ""
    if roundtrip and result.get("translation"):
        back_direction = REVERSE_DIRECTION[direction]
        back, _ = _translate_once(
            result["translation"],
            back_direction,
            script=TARGET_SCRIPT[back_direction],
            complete_fn=complete_fn,
            max_tokens=max_tokens,
            resources=res,
            exclude_pairs=exclude_pairs,
        )
        roundtrip_text = back.get("translation") or ""
        roundtrip_score = chrf(roundtrip_text, text)
    result["roundtrip"] = round(roundtrip_score, 4) if roundtrip_score is not None else None
    result["roundtrip_text"] = roundtrip_text
    result["evidence"] = {
        "term_coverage": context["term_coverage"],
        "matched_tokens": context["matched_tokens"],
        "content_tokens": context["content_tokens"],
        "best_example_score": context["best_example_score"],
        "examples": len(context["examples"]),
        "terms": len(context["terms"]),
    }
    if result.get("composed"):
        # Composition is never presented as attested: its own medium/low label
        # stands even if a round trip would score well.
        pass
    elif not result.get("translation"):
        result["confidence"] = "low"
    else:
        result["confidence"] = derive_confidence(
            context["term_coverage"], roundtrip_score or 0.0, context["best_example_score"]
        )
    return result


# ---------------------------------------------------------------------------
# Suggestion ledger
# ---------------------------------------------------------------------------


def record_suggestion(
    input_text: str,
    direction: str,
    engine_output: object,
    suggestion: str,
    action: str,
    *,
    path: str | Path = DEFAULT_SUGGESTIONS,
) -> dict:
    """Append one human correction to the ledger and return the record.

    The ledger is append-only on purpose: a correction is evidence about the
    engine, so it must never overwrite what the engine actually produced.
    """
    if action not in ("correct", "suggest", "decline"):
        raise ValueError("action must be correct, suggest or decline")
    if direction not in _ALL_DIRECTIONS:
        raise ValueError(f"unsupported direction {direction!r}")
    record = {
        "ts": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "input": input_text,
        "direction": direction,
        "engine": engine_output,
        "suggestion": suggestion,
        "action": action,
    }
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(record, ensure_ascii=False) + "\n")
    return record


# ---------------------------------------------------------------------------
# Offline stub (for a dry run without an API key)
# ---------------------------------------------------------------------------


def _prompt_field(prompt: str, name: str) -> str:
    match = re.search(rf"^{re.escape(name)}:\s*(.+)$", prompt, re.MULTILINE)
    return match.group(1).strip() if match else ""


_EXAMPLE_RE = re.compile(
    r"^\[ex \d+ score=[\d.]+\] HAR: (.*?) \|\| (EN|AM): (.*)$", re.MULTILINE
)
_TERM_RE = re.compile(r"^- (.*?) => .*? D:(.*?) \(id:(.*?)\)$", re.MULTILINE)


def offline_complete(prompt: str, *, max_tokens: int = 0, **_kwargs) -> dict:
    """Deterministic nearest-example baseline, not a model.

    Why it exists: ``--eval`` must be runnable on a machine without
    SUBQ_API_KEY.  It reads only the evidence the real engine assembled, so its
    numbers describe retrieval quality and the plumbing - never model quality.
    """
    direction = _prompt_field(prompt, "DIRECTION") or "en-har"
    target = TARGET_LANG.get(direction, "har")
    examples = [
        {"harari": h, "parallel": p, "lang": l}
        for h, l, p in _EXAMPLE_RE.findall(prompt)
    ]
    terms = [{"term": t, "gloss": g, "lexeme_id": i} for t, g, i in _TERM_RE.findall(prompt)]
    if examples:
        best = examples[0]
        translation = best["harari"] if target == "har" else best["parallel"]
        back = best["parallel"] if target == "har" else best["harari"]
    else:
        translation = ""
        back = ""
    payload = {
        "translation": translation,
        "script": TARGET_SCRIPT.get(direction, "geez"),
        "back_translation": back,
        "confidence": "low",
        "alternatives": [],
        "notes": "offline nearest-example stub; no model was called",
        "matched_terms": terms[:5],
    }
    return {
        "content": json.dumps(payload, ensure_ascii=False),
        "usage": {},
        "seconds": 0.0,
        "model": "offline-stub",
    }


# ---------------------------------------------------------------------------
# Evaluation
# ---------------------------------------------------------------------------


def _pair_sides(pair: dict, direction: str) -> tuple[str, str]:
    if SOURCE_LANG[direction] == "har":
        return pair.get("harari", ""), pair.get("parallel", "")
    return pair.get("parallel", ""), pair.get("harari", "")


def sample_pairs(
    pairs: ParallelIndex,
    n: int,
    *,
    direction: str = "en-har",
    seed: int = EVAL_SEED,
) -> list[int]:
    """Deterministic held-out sample: sort eligible indices, then Random(seed).sample.

    The seed and algorithm are part of the contract (EVAL_SEED = 13) so the same
    corpus always yields the same evaluation rows.
    """
    if direction not in ("en-har", "am-har"):
        raise ValueError("evaluation needs an X->Harari direction so the reference is Harari")
    lang = SOURCE_LANG[direction]
    wanted_script = "latin" if lang == "en" else "ethiopic"
    eligible = [
        i
        for i, rec in enumerate(pairs.records)
        if rec.get("lang") == lang
        and _script_of(rec.get("parallel", "")) == wanted_script
        and tokenize(rec.get("harari", ""))
        and tokenize(rec.get("parallel", ""))
    ]
    eligible.sort(
        key=lambda i: (
            pairs.records[i].get("source", ""),
            pairs.records[i].get("locator", ""),
            pairs.records[i].get("harari", ""),
            pairs.records[i].get("parallel", ""),
        )
    )
    rng = random.Random(seed)
    k = min(max(0, n), len(eligible))
    if not k:
        return []
    # sample() returns positions in the sorted eligible list, not record indices.
    return [eligible[j] for j in sorted(rng.sample(range(len(eligible)), k))]


def _mean_median(values: list[float]) -> dict:
    if not values:
        return {"mean": 0.0, "median": 0.0}
    ordered = sorted(values)
    mid = len(ordered) // 2
    median = ordered[mid] if len(ordered) % 2 else (ordered[mid - 1] + ordered[mid]) / 2
    return {"mean": round(sum(ordered) / len(ordered), 4), "median": round(median, 4)}


def run_eval(
    n: int,
    *,
    direction: str = "en-har",
    seed: int = EVAL_SEED,
    complete_fn: Callable[..., dict] = complete,
    max_tokens: int = 16000,
    resources: TranslationResources | None = None,
    out_path: str | Path | None = DEFAULT_EVAL,
    mode: str | None = None,
) -> dict:
    """Run N held-out pairs and report round trip, term coverage, headword hits.

    The reference is always the Harari side (the pair is run in the reverse of
    the dictionary's headword->gloss direction), so "the reference's own
    headword" is well defined: a lexeme attested in the reference Harari.
    """
    res = resources or load_resources()
    indices = sample_pairs(res.pairs, n, direction=direction, seed=seed)
    rows: list[dict] = []
    for idx in indices:
        pair = res.pairs.records[idx]
        source_text, reference = _pair_sides(pair, direction)
        error = None
        try:
            result = translate(
                source_text,
                direction,
                script=TARGET_SCRIPT[direction],
                complete_fn=complete_fn,
                max_tokens=max_tokens,
                resources=res,
                exclude_pairs={idx},
                roundtrip=True,
            )
        except Exception as exc:  # one bad request must not kill the sample
            error = f"{type(exc).__name__}: {exc}"
            result = {
                "translation": "",
                "roundtrip": 0.0,
                "roundtrip_text": "",
                "matched_terms": [],
                "confidence": "low",
                "model_confidence": None,
                "notes": error,
            }
        ref_tokens = tokenize(reference)
        covered = res.lexicon.covered_tokens(ref_tokens)
        coverage = len(covered) / len(ref_tokens) if ref_tokens else 0.0
        ref_ids = res.lexicon.lexeme_ids_for(ref_tokens)
        out_ids = {
            t.get("lexeme_id")
            for t in result.get("matched_terms", [])
            if t.get("lexeme_id")
        }
        rows.append(
            {
                "pair_index": idx,
                "input": source_text,
                "reference": reference,
                "output": result.get("translation", ""),
                "back_translation": result.get("roundtrip_text", ""),
                "roundtrip": result.get("roundtrip", 0.0),
                "confidence": result.get("confidence"),
                "model_confidence": result.get("model_confidence"),
                "reference_coverage": round(coverage, 4),
                "reference_lexemes": sorted(ref_ids),
                "matched_terms": result.get("matched_terms", []),
                "headword_hit": bool(ref_ids & out_ids),
                "notes": result.get("notes", ""),
                "error": error,
            }
        )
    report = {
        "generated_by": "harari_ctx.translate",
        "mode": mode or ("offline_stub" if complete_fn is offline_complete else "model"),
        "direction": direction,
        "seed": seed,
        "sampling": "sort eligible pairs by (source, locator, harari, parallel); random.Random(seed).sample",
        "n_requested": n,
        "n_run": len(rows),
        "roundtrip": _mean_median([r["roundtrip"] for r in rows]),
        "reference_lexicon_coverage": _mean_median([r["reference_coverage"] for r in rows]),
        "headword_hit_rate": round(
            sum(1 for r in rows if r["headword_hit"]) / len(rows), 4
        ) if rows else 0.0,
        "n_with_translation": sum(1 for r in rows if r["output"]),
        "n_errors": sum(1 for r in rows if r.get("error")),
        "confidence_counts": dict(Counter(r["confidence"] for r in rows)),
        "rows": rows,
    }
    if out_path is not None:
        target = Path(out_path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return report


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def _parse_engine_arg(value: str) -> object:
    if not value:
        return {}
    if value.startswith("@"):
        return json.loads(Path(value[1:]).read_text(encoding="utf-8"))
    try:
        return json.loads(value)
    except json.JSONDecodeError:
        return value


def _print_eval(report: dict) -> None:
    print(
        f"eval mode={report['mode']} direction={report['direction']} "
        f"n={report['n_run']} seed={report['seed']}"
    )
    print(
        "roundtrip mean={mean} median={median} | reference coverage mean={cmean} "
        "median={cmedian} | headword hit={hit}".format(
            mean=report["roundtrip"]["mean"],
            median=report["roundtrip"]["median"],
            cmean=report["reference_lexicon_coverage"]["mean"],
            cmedian=report["reference_lexicon_coverage"]["median"],
            hit=report["headword_hit_rate"],
        )
    )


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(
        prog="harari_ctx.translate",
        description="Whole-context Harari translation, evaluation and correction ledger.",
    )
    sub = p.add_subparsers(dest="cmd")

    t = sub.add_parser("translate", help="translate one text")
    t.add_argument("text", nargs="?")
    t.add_argument("--direction", default="en-har", choices=DIRECTIONS)
    t.add_argument("--script", default=None, choices=ALLOWED_SCRIPTS)
    t.add_argument("--max-tokens", type=int, default=16000)
    t.add_argument("--json", action="store_true", help="print the whole result object")
    t.add_argument("--roundtrip", action="store_true", help="also run the reverse check (slower)")
    t.add_argument("--eval", type=int, metavar="N", help="run N held-out pairs instead")
    t.add_argument("--seed", type=int, default=EVAL_SEED)
    t.add_argument("--out", default=str(DEFAULT_EVAL))
    t.add_argument("--offline", action="store_true", help="use the nearest-example stub")

    e = sub.add_parser("eval", help="held-out parallel-pair evaluation")
    e.add_argument("--n", "--eval", dest="n", type=int, default=20)
    e.add_argument("--direction", default="en-har", choices=("en-har", "am-har"))
    e.add_argument("--seed", type=int, default=EVAL_SEED)
    e.add_argument("--max-tokens", type=int, default=16000)
    e.add_argument("--out", default=str(DEFAULT_EVAL))
    e.add_argument("--offline", action="store_true")

    s = sub.add_parser("suggest", help="append a human correction to the ledger")
    s.add_argument("--input", required=True)
    s.add_argument("--direction", required=True, choices=DIRECTIONS)
    s.add_argument("--engine", default="{}", help="engine output as JSON, @file, or plain text")
    s.add_argument("--suggestion", required=True)
    s.add_argument("--action", required=True, choices=("correct", "suggest", "decline"))
    s.add_argument("--out", default=str(DEFAULT_SUGGESTIONS))

    args = p.parse_args(argv)

    if args.cmd is None:
        p.print_help()
        return 2

    if args.cmd == "translate":
        if args.eval is not None:
            report = run_eval(
                args.eval,
                seed=args.seed,
                out_path=args.out,
                complete_fn=offline_complete if args.offline else complete,
            )
            _print_eval(report)
            return 0
        if not args.text:
            t.error("text is required unless --eval is used")
        result = translate(
            args.text,
            args.direction,
            script=args.script or TARGET_SCRIPT[args.direction],
            max_tokens=args.max_tokens,
            roundtrip=args.roundtrip,
        )
        print(json.dumps(result, ensure_ascii=False, indent=2) if args.json else result["translation"])
        return 0

    if args.cmd == "eval":
        report = run_eval(
            args.n,
            direction=args.direction,
            seed=args.seed,
            max_tokens=args.max_tokens,
            out_path=args.out,
            complete_fn=offline_complete if args.offline else complete,
        )
        _print_eval(report)
        return 0

    record = record_suggestion(
        args.input,
        args.direction,
        _parse_engine_arg(args.engine),
        args.suggestion,
        args.action,
        path=args.out,
    )
    print(json.dumps(record, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
