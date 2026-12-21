"""Minimal SubQ API client (OpenAI-compatible chat completions), stdlib only."""
from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.request

API_URL = os.environ.get("SUBQ_API_URL", "https://api.subq.ai/v1/chat/completions")
DEFAULT_MODEL = os.environ.get("SUBQ_MODEL", "subq-savant-1.4")


class SubQError(RuntimeError):
    pass


def _api_key() -> str:
    key = os.environ.get("SUBQ_API_KEY")
    if key:
        return key
    raise SubQError("set SUBQ_API_KEY (see .env.example)")


def complete(
    prompt: str,
    *,
    model: str = DEFAULT_MODEL,
    max_tokens: int = 8000,
    reasoning_effort: str | None = "low",
    timeout: int = 1800,
) -> dict:
    """One request. Returns content, usage and wall time."""
    payload: dict = {
        "model": model,
        "messages": [{"role": "user", "content": prompt}],
        "max_tokens": max_tokens,
    }
    if reasoning_effort:
        payload["reasoning_effort"] = reasoning_effort
    req = urllib.request.Request(
        API_URL,
        data=json.dumps(payload).encode(),
        headers={
            "Authorization": f"Bearer {_api_key()}",
            "Content-Type": "application/json",
        },
    )
    t0 = time.time()
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            data = json.load(r)
    except urllib.error.HTTPError as e:
        raise SubQError(f"HTTP {e.code}: {e.read().decode()[:2000]}") from e
    seconds = time.time() - t0

    choice = data["choices"][0]["message"]
    content = choice.get("content")
    if content is None:
        raise SubQError(
            "model returned no content (all output tokens went to reasoning; "
            "raise max_tokens or lower reasoning_effort)"
        )
    return {
        "content": content,
        "usage": data.get("usage", {}),
        "seconds": round(seconds, 1),
        "model": model,
    }
