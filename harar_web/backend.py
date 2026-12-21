"""Adapter from LibreTranslate-style language codes to the Harari engine.

Why a thin adapter: the engine already owns prompt assembly, reply validation
and evidence-derived confidence.  The web layer must not re-implement any of
that, so this module only maps language codes to engine directions and
reshapes the result into the API contract the UI consumes.
"""
from __future__ import annotations

import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

# The web app lives inside the engine repository; make ``harari_ctx``
# importable when the module is run directly from apps/translate.
REPO_ROOT = Path(__file__).resolve().parents[3]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from harari_ctx.normalize import normalize  # noqa: E402
from harari_ctx.translate import ALLOWED_SCRIPTS, translate as engine_translate  # noqa: E402

from .cache import TranslationCache  # noqa: E402

LANGUAGES: dict[str, dict[str, str]] = {
    "en": {"name": "English", "script": "latin"},
    "am": {"name": "Amharic", "script": "geez"},
    "har": {"name": "Harari", "script": "geez"},
}

DIRECTIONS = {
    ("en", "har"): "en-har",
    ("am", "har"): "am-har",
    ("har", "en"): "har-en",
}

DEFAULT_SCRIPT = {"en-har": "geez", "am-har": "geez", "har-en": "latin"}

_ETHIOPIC = range(0x1200, 0x1380)


class DirectionError(ValueError):
    """A request asked for a language pair the engine does not serve."""


def direction_for(source: str, target: str) -> str:
    """Map API language codes to an engine direction.

    Only the three public directions are exposed; ``har-am`` exists inside the
    engine as the round-trip leg of ``am-har`` and is deliberately not routable.
    """
    key = ((source or "").lower(), (target or "").lower())
    try:
        return DIRECTIONS[key]
    except KeyError:
        raise DirectionError(
            f"unsupported direction {key[0] or '?'}->{key[1] or '?'}; "
            "supported: en->har, am->har, har->en"
        ) from None


def resolve_script(direction: str, script: str | None = None) -> str:
    """Pick the output script, defaulting per direction.

    English output has no Ge'ez or Arabic mode, so a script pill only labels
    the source when translating to English.  For Harari output the caller may
    choose any of the three scripts the engine supports.
    """
    if direction == "har-en":
        return "latin"
    if not script:
        return DEFAULT_SCRIPT[direction]
    script = str(script).lower()
    if script not in ALLOWED_SCRIPTS:
        raise DirectionError(f"script must be one of {ALLOWED_SCRIPTS}, got {script!r}")
    return script


def detect_source(text: str, target: str) -> str:
    """Best-effort source language for ``source=auto``.

    Why the heuristic is deliberately weak: Harari is also written in Ge'ez,
    so Ethiopic script cannot distinguish Amharic from Harari.  The UI always
    sends an explicit direction; auto exists for API clients that accept the
    ambiguity.  Targeting English can only mean Harari input.
    """
    target = (target or "har").lower()
    if target == "en":
        return "har"
    has_ethiopic = any(ord(ch) in _ETHIOPIC for ch in text or "")
    return "am" if has_ethiopic else "en"


@dataclass(frozen=True)
class TranslationOutcome:
    """Engine result plus the routing facts the HTTP layer needs."""

    result: dict
    source: str
    target: str
    direction: str
    script: str
    cached: bool = False


class HararBackend:
    """Route one translation request into ``harari_ctx.translate``.

    ``translate_fn`` and ``resources`` are injectable so tests can use a fake
    engine and no network.  In production the defaults are the real engine and
    the committed lexicon/parallel/grammar artifacts.

    ``cache`` is an in-process LRU keyed by (normalized text, direction,
    script); pass a fresh one in tests, keep the default in a server process.
    """

    def __init__(
        self,
        translate_fn: Callable[..., dict] = engine_translate,
        resources: object | None = None,
        cache: TranslationCache | None = None,
    ) -> None:
        self._translate = translate_fn
        self._resources = resources
        self._cache = cache if cache is not None else TranslationCache()

    def translate(
        self,
        text: str,
        source: str,
        target: str,
        *,
        script: str | None = None,
        roundtrip: bool = False,
    ) -> TranslationOutcome:
        if not isinstance(text, str) or not text.strip():
            raise DirectionError("text is empty")
        target = (target or "har").lower()
        source = (source or "auto").lower()
        if source == "auto":
            source = detect_source(text, target)
        direction = direction_for(source, target)
        resolved = resolve_script(direction, script)
        key = (normalize(text), direction, resolved)
        hit = self._cache.get(key, roundtrip=roundtrip)
        if hit is not None:
            return TranslationOutcome(
                result=hit,
                source=source,
                target=target,
                direction=direction,
                script=resolved,
                cached=True,
            )
        kwargs = {"roundtrip": roundtrip}
        if self._resources is not None:
            kwargs["resources"] = self._resources
        result = self._translate(text, direction, script=resolved, **kwargs)
        # Cache only real translations: an honest gap or an engine error should
        # get another chance next time instead of being pinned for the TTL.
        notes = str(result.get("notes") or "")
        if result.get("translation") and not notes.startswith("engine error"):
            self._cache.put(key, result, roundtrip=roundtrip)
        return TranslationOutcome(
            result=result,
            source=source,
            target=target,
            direction=direction,
            script=resolved,
            cached=False,
        )


def api_response(result: dict, *, source: str) -> dict:
    """Reshape an engine result into the LibreTranslate contract plus extras.

    ``translatedText``/``alternatives``/``detectedLanguage`` keep the fork's
    clients working; ``harar`` carries the confidence, script, matched terms
    and round-trip evidence that make a translation inspectable.
    """
    alternatives = result.get("alternatives") or []
    return {
        "translatedText": result.get("translation", ""),
        "alternatives": alternatives,
        "detectedLanguage": {"language": source, "confidence": 100.0},
        "harar": {
            "confidence": result.get("confidence", "low"),
            "modelConfidence": result.get("model_confidence"),
            "script": result.get("script"),
            "composed": bool(result.get("composed")),
            "parts": result.get("parts") or [],
            "matchedTerms": result.get("matched_terms") or [],
            "notes": result.get("notes", ""),
            "roundtrip": result.get("roundtrip"),
            "roundtripText": result.get("roundtrip_text", ""),
            "evidence": result.get("evidence") or {},
        },
    }
