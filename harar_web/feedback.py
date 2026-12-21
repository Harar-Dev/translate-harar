"""Feedback storage for correct / suggest / decline.

Why append-only: a correction is evidence about what the engine actually
produced.  Overwriting the engine output would destroy the disagreement we
want to review and eventually learn from, so every action becomes one JSONL
record in the engine's suggestion ledger.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

from .backend import DIRECTIONS, DirectionError, direction_for

# Same sys.path bootstrap as backend.py: the app lives in the engine repo.
REPO_ROOT = Path(__file__).resolve().parents[3]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from harari_ctx.translate import DEFAULT_SUGGESTIONS, record_suggestion  # noqa: E402

ACTIONS = ("correct", "suggest", "decline")


class FeedbackError(ValueError):
    """The feedback payload is incomplete or names an unknown action."""


def ledger_path() -> Path:
    """Where the ledger lives, overridable for tests and deployments.

    The default is the engine's own suggestion file so web feedback and CLI
    feedback land in one place; a deployment can point at a persistent volume.
    """
    return Path(os.environ.get("HARAR_FEEDBACK_PATH") or DEFAULT_SUGGESTIONS)


def submit_feedback(
    *,
    input_text: str | None,
    action: str | None,
    suggestion: str = "",
    direction: str | None = None,
    source: str | None = None,
    target: str | None = None,
    engine_output: object = None,
    path: str | Path | None = None,
) -> dict:
    """Validate one feedback action and append it to the ledger.

    A decline is allowed to carry no replacement text; a correction or a
    suggestion without one is rejected because it would teach us nothing.
    """
    input_text = (input_text or "").strip()
    if not input_text:
        raise FeedbackError("input is required")
    action = (action or "").strip().lower()
    if action not in ACTIONS:
        raise FeedbackError(f"action must be one of {ACTIONS}")
    suggestion = (suggestion or "").strip()
    if action != "decline" and not suggestion:
        raise FeedbackError(f"action {action!r} needs a suggested translation")
    if not direction:
        if not source or not target:
            raise FeedbackError("direction or source+target is required")
        try:
            direction = direction_for(source, target)
        except DirectionError as exc:
            raise FeedbackError(str(exc)) from None
    if direction not in set(DIRECTIONS.values()):
        raise FeedbackError(f"direction must be one of {sorted(set(DIRECTIONS.values()))}")
    return record_suggestion(
        input_text,
        direction,
        engine_output,
        suggestion,
        action,
        path=path or ledger_path(),
    )
