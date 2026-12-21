"""Flask adapter for the Harar translate app.

Why Flask: the vendored upstream is a Flask app, so staying on the same stack
keeps the API contract and deployment story familiar.  Flask is imported
inside ``create_app`` so the stdlib test suite still runs on a machine that has
not installed the web dependencies.
"""
from __future__ import annotations

import os
from pathlib import Path

from .backend import HararBackend
from .feedback import submit_feedback
from .service import handle_feedback, handle_languages, handle_suggest, handle_translate

WEB_DIR = Path(__file__).resolve().parent / "web"


def create_app(backend=None, feedback_fn=submit_feedback):
    """Build the Flask app; dependencies are only needed when this is called."""
    try:
        from flask import Flask, jsonify, request, send_from_directory
    except ImportError as exc:  # pragma: no cover - exercised only without Flask
        raise RuntimeError(
            "Flask is required to serve the translate app; "
            "install apps/translate/requirements.txt"
        ) from exc

    app = Flask(__name__, static_folder=None)
    try:
        app.json.ensure_ascii = False  # keep Ge'ez and Arabic readable in responses
    except AttributeError:  # older Flask
        app.config["JSON_AS_ASCII"] = False
    backend = backend or HararBackend()

    def payload() -> dict:
        if request.is_json:
            data = request.get_json(silent=True)
            return data if isinstance(data, dict) else {}
        return request.form.to_dict()

    @app.get("/")
    def index():
        return send_from_directory(WEB_DIR, "index.html")

    @app.get("/assets/<path:name>")
    def asset(name: str):
        return send_from_directory(WEB_DIR, name)

    @app.get("/languages")
    def languages():
        return jsonify(handle_languages()[1])

    @app.get("/health")
    def health():
        return jsonify({"status": "ok"})

    @app.post("/translate")
    def translate_route():
        status, body = handle_translate(backend, payload())
        return jsonify(body), status

    @app.post("/feedback")
    def feedback_route():
        status, body = handle_feedback(payload(), feedback_fn=feedback_fn)
        return jsonify(body), status

    @app.post("/suggest")
    def suggest_route():
        status, body = handle_suggest(payload(), feedback_fn=feedback_fn)
        return jsonify(body), status

    @app.after_request
    def after_request(response):
        response.headers.setdefault("Access-Control-Allow-Origin", "*")
        response.headers.setdefault("Access-Control-Allow-Headers", "Content-Type")
        response.headers.setdefault("Access-Control-Allow-Methods", "GET, POST")
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        return response

    return app


def main() -> None:
    port = int(os.environ.get("PORT", "8080"))
    host = os.environ.get("HOST", "0.0.0.0")
    create_app().run(host=host, port=port)


if __name__ == "__main__":
    main()
