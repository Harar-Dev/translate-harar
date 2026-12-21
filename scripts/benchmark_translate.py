"""Time the pieces of a translation against the real model.

Usage (from the repo root, with SUBQ_API_KEY set):

    python scripts/benchmark_translate.py "house" "big house" --roundtrip

It prints one line per input and writes the full table to JSON when --out is
given.  The API key is only read from the environment; nothing here logs it.
"""
from __future__ import annotations

import argparse
import json
import statistics
import sys
import time
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from harari_ctx import translate as T  # noqa: E402


def run_case(text: str, direction: str, script: str, resources, roundtrip: bool) -> dict:
    t0 = time.perf_counter()
    context = T.assemble_context(text, direction, resources)
    assemble = time.perf_counter() - t0
    prompt = T.build_prompt(text, direction, context, script=script)

    t0 = time.perf_counter()
    reply = T.complete(prompt, max_tokens=16000)
    model = time.perf_counter() - t0
    try:
        data = T.validate_reply(reply["content"])
    except ValueError as exc:
        data = {"translation": "", "error": str(exc)}

    rt_assemble = rt_model = 0.0
    back_text = ""
    if roundtrip and data.get("translation"):
        back_direction = T.REVERSE_DIRECTION[direction]
        t0 = time.perf_counter()
        back_context = T.assemble_context(data["translation"], back_direction, resources)
        rt_assemble = time.perf_counter() - t0
        back_prompt = T.build_prompt(
            data["translation"], back_direction, back_context, script=T.TARGET_SCRIPT[back_direction]
        )
        t0 = time.perf_counter()
        back_reply = T.complete(back_prompt, max_tokens=16000)
        rt_model = time.perf_counter() - t0
        try:
            back_text = T.validate_reply(back_reply["content"]).get("translation", "")
        except ValueError:
            back_text = ""

    return {
        "input": text,
        "direction": direction,
        "script": script,
        "prompt_chars": len(prompt),
        "terms": len(context["terms"]),
        "examples": len(context["examples"]),
        "assemble_s": round(assemble, 3),
        "model_s": round(model, 1),
        "roundtrip_assemble_s": round(rt_assemble, 3),
        "roundtrip_model_s": round(rt_model, 1),
        "translation": data.get("translation", ""),
        "back_translation": back_text,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("text", nargs="+", help="one or more inputs")
    parser.add_argument("--direction", default="en-har", choices=T.DIRECTIONS)
    parser.add_argument("--script", default=None, choices=T.ALLOWED_SCRIPTS)
    parser.add_argument("--roundtrip", action="store_true", help="also time the reverse call")
    parser.add_argument("--out", default=None, help="write the full table as JSON here")
    args = parser.parse_args(argv)
    script = args.script or T.TARGET_SCRIPT[args.direction]

    t0 = time.perf_counter()
    resources = T.load_resources()
    cold = time.perf_counter() - t0
    t0 = time.perf_counter()
    T.load_resources()
    warm = time.perf_counter() - t0

    rows = [run_case(text, args.direction, script, resources, args.roundtrip) for text in args.text]
    print(f"load_resources cold={cold:.3f}s warm={warm:.3f}s")
    for row in rows:
        print(json.dumps(row, ensure_ascii=False))
    if rows:
        print(
            "median model_s={:.1f}s median assemble_s={:.3f}s".format(
                statistics.median(r["model_s"] for r in rows),
                statistics.median(r["assemble_s"] for r in rows),
            )
        )
    if args.out:
        Path(args.out).write_text(
            json.dumps(
                {"load_cold_s": round(cold, 3), "load_warm_s": round(warm, 3), "rows": rows},
                ensure_ascii=False,
                indent=2,
            )
            + "\n",
            encoding="utf-8",
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
