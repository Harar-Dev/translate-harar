# Latency notes

Measured on 2026-12-21 against the real SubQ API (`subq-savant-1.4`) from a
local server, with the committed lexicon, parallel corpus and grammar loaded.
The API key came from the environment and is not recorded here.

## Method

For each input the benchmark times four pieces separately:

1. `load_resources()` - build the lexicon and parallel indexes.
2. `assemble_context()` - match terms, rank examples, slice grammar.
3. the main model call, including one repair retry if the reply is invalid.
4. the round-trip model call (reverse direction), when it runs.

Inputs: `house`, `big house`, `my house` (en-har, Ge'ez output). Wall time is
dominated by the model's reasoning tokens, so it varies a lot between calls;
medians are over three main calls. The round trip ran on fewer inputs because a
translation that is honestly empty does not get a round trip.

## Before / after

| Piece | Before | After | Notes |
| --- | --- | --- | --- |
| Resource load per request | **5.08 s** (cold 6.66 s) | **0.00 s** (cold 6.89 s once) | Indexes are now built once per process instead of once per request. |
| Context assembly | 0.028 s | 0.030 s | Unchanged; negligible either way. |
| Prompt size, characters | 5380 / 5763 / 5699 | 4094 / 4477 / 4413 | **-24%**; grammar was 56% of the prompt. |
| Prompt tokens | 1852 / 2062 / 1946 | 1373 / 1583 / 1607 | **-20%**. |
| Main model call | **12.2 s** median (12.2, 10.7, 60.6) | **12.4 s** median (12.4, 14.6, 8.5) | Model-bound: no measurable change from the smaller prompt. |
| Round-trip model call | Always ran: 2.8 s, 28.4 s | **0 s by default** (9.3 s when toggled on) | One full call removed from the default path. |
| Total, `house` example | **20.1 s** | **12.4 s** | 1.6x; round trip off. |
| Repeat of the same request | 20.1 s | **0.003 s** | In-process cache hit. |

End-to-end through the Flask server: the first `house` request took 19.72 s
(cold resource load included), the identical repeat took 0.0027 s and returned
`"cached": true`. With the round-trip toggle on, `house` (Latin output) took
36.37 s, returned a round-trip score of 1.0 and confidence `high`.

## What changed, and what did not

- **Round trip is opt-in.** It used to run on every non-empty translation. It is
  now a toggle, off by default. The score feeds confidence, so without it the
  published confidence cannot reach `high`; that is intentional, not a
  regression.
- **Resource indexes are cached.** `load_resources()` used to rebuild both
  indexes on every request even though the raw records were cached. That was
  the largest deterministic cost.
- **Grammar is ranked against the input.** The fixed 48-cell verb slice became
  at most 16 cells, input-relevant first. Matched lexemes and all 12 parallel
  examples are unchanged. This cut the prompt by 20-24% but did not change the
  main call's wall time beyond model variance, so it is a prompt-cost win, not
  a latency claim.
- **Repeated requests are cached** in-process: key
  `(normalized text, direction, script)`, TTL 3600 s, 256 entries, LRU. Each key
  keeps one entry per round-trip mode because the round trip changes confidence.
  The cache is per worker process; a restart or a different worker is a miss.

The model call is the floor. On this engine a short input can still spend 60 s
in reasoning, so the honest expectation for a fresh translation is roughly
8-20 s, and a cached one is instant.
