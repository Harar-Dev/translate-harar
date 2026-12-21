"""English function words with an attested Harari counterpart.

The lexicon is Harari-first, so English pronouns, determiners and the copula are
often absent from it even when the grammar reference attests a Harari form.  This
layer maps those words (and a few multi-word cells such as "he is") to the grammar
reference, keeping the section index and locator as the source of every entry.

Only attested mappings live in ``grammar_words.json``.  Words with no attested
cell are listed under ``gaps`` with a reason, so composition can say what is
missing instead of refusing or inventing a form.
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

DEFAULT_GRAMMAR_WORDS = Path(__file__).resolve().parent / "grammar_words.json"


@dataclass(frozen=True)
class FunctionWord:
    """One English surface (possibly multi-word) and its attested Harari cell."""

    en: str
    tokens: tuple[str, ...]
    kind: str
    role: str
    source: str
    harari: str = ""
    candidates: tuple[str, ...] = ()
    note: str = ""

    @property
    def resolved(self) -> bool:
        return bool(self.harari)


class FunctionWords:
    """Lookup table for the function-word layer.

    ``match`` is longest-phrase-first so "i am not" wins over "i am" and "i".
    """

    def __init__(self, data: dict | None = None):
        data = data or {}
        self.meta = data.get("meta") or {}
        self.gaps = {
            str(k).casefold(): str(v) for k, v in (data.get("gaps") or {}).items()
        }
        self.entries: list[FunctionWord] = []
        for row in data.get("words") or []:
            en = str(row.get("en") or "").strip()
            if not en:
                continue
            self.entries.append(
                FunctionWord(
                    en=en,
                    tokens=tuple(en.casefold().split()),
                    kind=str(row.get("kind") or "function"),
                    role=str(row.get("role") or "function"),
                    source=str(row.get("source") or ""),
                    harari=str(row.get("harari") or ""),
                    candidates=tuple(str(c) for c in row.get("candidates") or ()),
                    note=str(row.get("note") or ""),
                )
            )
        self._by_tokens: dict[tuple[str, ...], FunctionWord] = {
            e.tokens: e for e in self.entries
        }
        self._by_first: dict[str, list[FunctionWord]] = {}
        for entry in self.entries:
            self._by_first.setdefault(entry.tokens[0], []).append(entry)
        for group in self._by_first.values():
            group.sort(key=lambda e: -len(e.tokens))
        self._max_len = max((len(e.tokens) for e in self.entries), default=0)

    @classmethod
    def load(cls, path: str | Path = DEFAULT_GRAMMAR_WORDS) -> "FunctionWords":
        return _load_function_words(str(Path(path)))

    def match(self, tokens: list[str], start: int = 0) -> tuple[FunctionWord, int] | None:
        """Longest attested English phrase beginning at ``tokens[start]``."""
        if start >= len(tokens):
            return None
        first = tokens[start].casefold()
        for entry in self._by_first.get(first, ()):
            end = start + len(entry.tokens)
            if tuple(t.casefold() for t in tokens[start:end]) == entry.tokens:
                return entry, len(entry.tokens)
        return None

    def gap_reason(self, token: str) -> str | None:
        return self.gaps.get(token.casefold())


@lru_cache(maxsize=4)
def _load_function_words(path: str) -> FunctionWords:
    target = Path(path)
    if not target.exists():
        return FunctionWords()
    return FunctionWords(json.loads(target.read_text(encoding="utf-8")))


def load_function_words(path: str | Path = DEFAULT_GRAMMAR_WORDS) -> FunctionWords:
    """Load (once per path) the committed function-word table."""
    return _load_function_words(str(Path(path)))
