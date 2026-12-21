"""Diacritic-aware normalization for Harari headword matching."""
from __future__ import annotations

import unicodedata

# Combining marks used by the scholarly transliteration (macrons, breves,
# underdots, carons, ...) plus the modifier letters Leslau mixes in.
_EXTRA = set("ʻʼʔʕʷħṣṭḍẓšžčǧḫḫʿʾ")


def strip_diacritics(s: str) -> str:
    decomposed = unicodedata.normalize("NFD", s)
    return "".join(c for c in decomposed if unicodedata.category(c) != "Mn")


def normalize(s: str) -> str:
    """Canonical form for comparing two spellings of the same headword."""
    s = strip_diacritics(s)
    s = "".join(c for c in s if c not in _EXTRA)
    s = s.replace("(", " ").replace(")", " ").strip()
    return " ".join(s.split()).casefold()


def same_word(a: str, b: str) -> bool:
    return normalize(a) == normalize(b)
