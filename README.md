# translate.harar.dev

Harari translation web app and JSON API, deployed as a standalone repo. It is a
tailored fork of [LibreTranslate](https://github.com/LibreTranslate/LibreTranslate):
the API shape and self-hosted posture are upstream's, the Argos backend is
replaced by the Harari Context Engine, and the Vue/Materialize screen is replaced
by a Harar design-language UI.

The upstream tree is vendored untouched in `upstream/` so the fork stays
diffable. Our code lives beside it in `harar_web/`, and the engine modules it
imports are vendored in `harari_ctx/`.

## Layout

```
.
  harar_web/            Flask adapter, service handlers, feedback ledger, UI
    backend.py          language codes -> harari_ctx.translate directions
    feedback.py         correct / suggest / decline -> suggestion ledger
    cache.py            in-process LRU + TTL translation cache
    service.py          HTTP-agnostic request handlers
    server.py           thin Flask adapter
    web/                Harar UI (HTML, CSS, vanilla JS)
  harari_ctx/           engine modules imported by the app (MIT, see NOTICE.md)
  upstream/             LibreTranslate at a recorded commit (AGPL-3.0)
  tests/                stdlib unittest, fake backend, no network
  scripts/
    fetch_runtime_data.py   build-time artifact download
  Dockerfile
  docker-compose.yml
  requirements.txt
```

## Run locally

The engine is stdlib-only; only the HTTP shell needs third-party packages.

```sh
uv venv .venv
. .venv/bin/activate
uv pip install -r requirements.txt

# The engine reads the key from the environment; never commit it.
export SUBQ_API_KEY=...
# Optional: keep the ledger out of the source tree.
export HARAR_FEEDBACK_PATH=/tmp/translate_suggestions.jsonl
python -m harar_web.server
```

Open <http://127.0.0.1:8080>. `PORT` and `HOST` are read from the environment.
For a production-style process:

```sh
waitress-serve --call --host=0.0.0.0 --port=8080 harar_web.server:create_app
```

`/health` and `/languages` work without any runtime data or API key. `/translate`
needs both: the artifacts described below and `SUBQ_API_KEY`.

## Runtime data

The engine reads three artifacts that are not committed here (they are large and
versioned in the engine repo):

```
exports/lexicon.jsonl
results/parallel_corpus.jsonl
results/grammar_reference.json
```

The Dockerfile fetches them at build time from the public raw URLs under
`https://raw.githubusercontent.com/axialhash/harari-context-engine/main/`.
Build arguments:

| Argument | Default | Meaning |
| --- | --- | --- |
| `FETCH_RUNTIME_DATA` | `1` | Set to `0` to skip the download (offline build) |
| `RUNTIME_DATA_BASE` | engine `main` raw URL | Alternate base URL for the same paths |

The download is best-effort. If a file cannot be fetched the build still
succeeds, `/health` still answers, and `/translate` returns 502 until the data is
available. For a local run, put the three files at those paths in this repo.

## Docker

```sh
docker network create harar_net   # once, if it does not exist
SUBQ_API_KEY=... docker compose up -d --build
```

The service is `translate-app`, joins the external `harar_net` network, publishes
port 8080 and keeps the feedback ledger on the `translate-feedback` volume.

## API

| Method | Path | Purpose |
| --- | --- | --- |
| `GET` | `/` | Harar UI |
| `GET` | `/languages` | supported languages, directions and scripts |
| `GET` | `/health` | liveness probe |
| `POST` | `/translate` | translate text (JSON or form) |
| `POST` | `/feedback` | `correct`, `suggest` or `decline` |
| `POST` | `/suggest` | LibreTranslate-compatible alias for `suggest` |

`/translate` accepts `q` (string or list), `source` (`en`, `am`, `har` or `auto`),
`target` (`en` or `har`), an optional `script` (`geez`, `latin`, `arabic`) for
Harari output, and an optional `roundtrip` (boolean, default `false`).

`roundtrip` runs one extra reverse model call and reports a back-translation
score. It is off by default because it doubles the model work; the published
confidence can only reach `high` when it has run.

```sh
curl -s http://127.0.0.1:8080/translate \
  -H 'Content-Type: application/json' \
  -d '{"q":"cold water","source":"en","target":"har","script":"geez"}'
```

The response keeps the fork's `translatedText`, `alternatives` and
`detectedLanguage` keys and adds a `harar` object with confidence, script,
matched lexicon terms, round-trip score and the evidence behind the confidence.
`harar.roundtrip` is `null` when the round trip did not run, and
`harar.cached` is `true` when the answer came from the in-process cache.

When no attested example covers the input but every content word matches a
lexeme and the needed morphology is listed in the grammar reference,
`translatedText` is composed from those parts and `harar.composed` is `true`.
The result is always labelled "Composed from attested parts; not attested as a
phrase" in `harar.notes`, its confidence stays `medium` or `low`, and
`harar.parts` lists each `surface`, `lexeme_id`, `gloss`, `role` (`stem`,
`suffix`, `prefix`, `particle` or a grammar category such as `pronoun`) and
`source`.

English function words (pronouns, demonstratives, the copula and negation) are
mapped in `harari_ctx/grammar_words.json`, sourced cell by cell from
`results/grammar_reference.json`. Only attested mappings are listed; a word
with no cell is a gap. If the only unmatched tokens are function words or tense
markers, the engine still composes a labelled best effort and `harar.gaps` says
what is missing (for example a past-tense auxiliary). An unknown CONTENT word
still refuses, and `harar.parts` shows whatever matched.

## Latency and caching

Results are cached in-process by `(normalized text, direction, script)` with a
one-hour TTL and LRU eviction (256 entries). The cache is per worker process and
is skipped for empty or failed translations. The round trip is opt-in, and the
lexicon indexes are built once per process. See
[docs/latency.md](docs/latency.md) for the measured before/after numbers.

Feedback is append-only JSONL; a correction never overwrites what the engine
produced.

## Tests

No network, no API key, no model: the engine call is faked.

```sh
python -m unittest discover -s tests -t .
```

Route tests are skipped automatically when Flask is not installed.

The basic-phrases smoke eval is a hand-made set of twenty short phrases (not a
gold benchmark). It stubs the model out, so it measures the deterministic
lexicon/composition path, and it needs the runtime artifacts:

```sh
python -m harari_ctx.basic_phrases
```

## License

The vendored upstream and the web app are AGPL-3.0; see `NOTICE.md` and
`upstream/LICENSE`. The vendored `harari_ctx/` modules are MIT; see `LICENSE` and
`harari_ctx/NOTICE.md`. Because this is a network service built on AGPL code, the
corresponding source must stay available to its users: this repository is it.
`upstream/TRADEMARK.md` applies; do not present the service as the official
LibreTranslate product.
