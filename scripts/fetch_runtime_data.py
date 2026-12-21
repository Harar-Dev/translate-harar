"""Fetch the engine's runtime artifacts while the image is built.

Why not commit them: the lexicon alone is tens of megabytes and changes with
the engine repo, not with this app.  The public raw URLs are the same artifacts
the engine reads (harari_ctx/translate.py resolves them under ``ROOT``).

Why best-effort: ``/health`` must answer even when a download fails, so every
error is a warning and the script exits 0.  ``/translate`` then returns 502
until the files exist; it never fabricates a translation from missing evidence.
"""
from __future__ import annotations

import sys
import urllib.error
import urllib.request
from pathlib import Path

DEFAULT_BASE = "https://raw.githubusercontent.com/axialhash/harari-context-engine/main"
FILES = (
    "exports/lexicon.jsonl",
    "results/parallel_corpus.jsonl",
    "results/grammar_reference.json",
)
TIMEOUT = 120


def fetch(url: str, dest: Path) -> int:
    """Download one file atomically; return its size in bytes."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    part = dest.with_name(dest.name + ".part")
    with urllib.request.urlopen(url, timeout=TIMEOUT) as response:
        with part.open("wb") as fh:
            while chunk := response.read(1 << 20):
                fh.write(chunk)
    # Rename only after a complete download so a truncated file never looks valid.
    part.replace(dest)
    return dest.stat().st_size


def main(argv: list[str]) -> int:
    base = (argv[1] if len(argv) > 1 else DEFAULT_BASE).rstrip("/")
    root = Path(argv[2] if len(argv) > 2 else "/app")
    failures: list[str] = []
    for relative in FILES:
        try:
            size = fetch(f"{base}/{relative}", root / relative)
            print(f"fetched {relative} ({size} bytes)")
        except (urllib.error.URLError, OSError) as exc:
            failures.append(relative)
            print(f"WARNING: could not fetch {relative}: {exc}", file=sys.stderr)
    if failures:
        print(
            "WARNING: missing runtime data: "
            + ", ".join(failures)
            + "; /health still works, /translate will return 502",
            file=sys.stderr,
        )
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
