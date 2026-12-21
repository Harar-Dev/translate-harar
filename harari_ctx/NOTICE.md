# harari_ctx (vendored)

These modules are copied verbatim from the Harari Context Engine
(https://github.com/axialhash/harari-context-engine) under its MIT license; see
the repository root `LICENSE`. Only what the web app imports is vendored:

- `translate.py` - the translation engine (`translate`, `record_suggestion`, ...)
- `client.py` - SubQ chat-completions client (reads `SUBQ_API_KEY`)
- `normalize.py` - diacritic-aware normalization used by the engine
- `__init__.py` - package marker

Keep them in sync with the engine repo when the app depends on newer behavior.
