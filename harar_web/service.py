"""HTTP-agnostic request handlers for the translate app.

Why keep them out of Flask: the same logic is exercised by unittest without a
server or network, and the routes stay a thin adapter over these functions.
"""
from __future__ import annotations

from .backend import (
    DEFAULT_SCRIPT,
    DIRECTIONS,
    LANGUAGES,
    DirectionError,
    HararBackend,
    api_response,
)
from .feedback import ACTIONS, FeedbackError, submit_feedback


def handle_languages() -> tuple[int, dict]:
    """Describe what this deployment can translate and in which scripts."""
    return 200, {
        "languages": [
            {"code": code, "name": info["name"], "script": info["script"]}
            for code, info in LANGUAGES.items()
        ],
        "directions": [
            {"source": src, "target": tgt, "direction": direction}
            for (src, tgt), direction in DIRECTIONS.items()
        ],
        "scripts": ["geez", "latin", "arabic"],
        "defaultScripts": DEFAULT_SCRIPT,
    }


def _add_routing(body: dict, outcome) -> dict:
    body["harar"].update(
        {
            "direction": outcome.direction,
            "source": outcome.source,
            "target": outcome.target,
            "targetScript": outcome.script,
            "cached": outcome.cached,
        }
    )
    return body


def _as_bool(value) -> bool:
    """Accept JSON booleans and the string forms a form post can carry."""
    if isinstance(value, str):
        return value.strip().lower() in {"1", "true", "yes", "on"}
    return bool(value)


def handle_translate(backend: HararBackend, payload: dict) -> tuple[int, dict]:
    """Translate one string or a batch, returning the fork's API shape.

    A batch keeps the LibreTranslate convention: one entry per input, in the
    same order, under each response key.

    ``roundtrip`` is opt-in: it runs one extra reverse model call and lets the
    confidence reach "high".  Off by default so the common request pays for one
    model call, not two.
    """
    text = payload.get("q", payload.get("text"))
    target = (payload.get("target") or "").strip().lower()
    source = (payload.get("source") or "auto").strip().lower()
    script = payload.get("script")
    roundtrip = _as_bool(payload.get("roundtrip", False))
    if not target:
        return 400, {"error": "missing target language"}
    if text is None or text == "":
        return 400, {"error": "missing q (text to translate)"}

    is_batch = isinstance(text, list)
    texts = text if is_batch else [text]
    if any(not isinstance(item, str) or not item.strip() for item in texts):
        return 400, {"error": "every q item must be non-empty text"}

    outcomes = []
    for item in texts:
        try:
            outcomes.append(
                backend.translate(
                    item, source, target, script=script, roundtrip=roundtrip
                )
            )
        except DirectionError as exc:
            return 400, {"error": str(exc)}
        except Exception as exc:  # engine failures are reported, never hidden
            return 502, {"error": f"translation engine failed: {exc}"}

    if not is_batch:
        return 200, _add_routing(api_response(outcomes[0].result, source=outcomes[0].source), outcomes[0])

    bodies = [_add_routing(api_response(o.result, source=o.source), o) for o in outcomes]
    return 200, {
        "translatedText": [b["translatedText"] for b in bodies],
        "alternatives": [b["alternatives"] for b in bodies],
        "detectedLanguage": [b["detectedLanguage"] for b in bodies],
        "harar": [b["harar"] for b in bodies],
    }


def handle_feedback(payload: dict, *, feedback_fn=submit_feedback) -> tuple[int, dict]:
    """Record a correct / suggest / decline action in the ledger."""
    try:
        record = feedback_fn(
            input_text=payload.get("input", payload.get("q")),
            action=payload.get("action"),
            suggestion=payload.get("suggestion", payload.get("s", "")),
            direction=payload.get("direction"),
            source=payload.get("source"),
            target=payload.get("target"),
            engine_output=payload.get("engine", payload.get("engine_output")),
        )
    except (FeedbackError, ValueError) as exc:
        return 400, {"error": str(exc)}
    return 200, {"success": True, "record": record}


def handle_suggest(payload: dict, *, feedback_fn=submit_feedback) -> tuple[int, dict]:
    """LibreTranslate-compatible /suggest alias.

    The upstream form fields (q, s, source, target) predate the richer feedback
    actions, so they map onto a plain ``suggest`` record instead of being
    rejected.
    """
    forwarded = dict(payload)
    forwarded["action"] = "suggest"
    forwarded["input"] = payload.get("input", payload.get("q"))
    forwarded["suggestion"] = payload.get("suggestion", payload.get("s", ""))
    return handle_feedback(forwarded, feedback_fn=feedback_fn)


__all__ = [
    "ACTIONS",
    "handle_feedback",
    "handle_languages",
    "handle_suggest",
    "handle_translate",
]
