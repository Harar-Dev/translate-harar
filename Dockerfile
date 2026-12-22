# translate.harar.dev - Harari translation web app.
#
# Build context is this repository root.  The image is self-contained: the app,
# the vendored harari_ctx modules and the runtime artifacts are all inside it.
FROM python:3.14-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

# Requirements first so editing the app does not invalidate the pip layer.
COPY requirements.txt /tmp/requirements.txt
RUN pip install --no-cache-dir -r /tmp/requirements.txt

# Keep the import layout the app expects: harar_web lives at
# apps/translate/harar_web because feedback.py resolves the engine root as
# Path(__file__).parents[3]; harari_ctx sits at the root so translate.py's
# ROOT (parent.parent) is /app and the artifacts below resolve.
COPY harari_ctx /app/harari_ctx
COPY harar_web /app/apps/translate/harar_web
COPY __init__.py /app/apps/translate/__init__.py
RUN touch /app/apps/__init__.py

COPY scripts/fetch_runtime_data.py /tmp/fetch_runtime_data.py

# Runtime artifacts are fetched from public raw URLs, never baked into the repo.
# FETCH_RUNTIME_DATA=0 is the documented offline fallback.  The script is
# best-effort on purpose: a failed download only warns, /health still answers,
# and /translate degrades to 502 until the data is present.
ARG FETCH_RUNTIME_DATA=1
ARG RUNTIME_DATA_BASE=https://raw.githubusercontent.com/Harar-Dev/harari-context-engine/main
RUN if [ "$FETCH_RUNTIME_DATA" = "1" ]; then \
      python /tmp/fetch_runtime_data.py "$RUNTIME_DATA_BASE" /app; \
    else \
      echo "FETCH_RUNTIME_DATA=0: skipping runtime data download"; \
    fi

# Run unprivileged; /data is the only writable path (feedback ledger volume).
RUN groupadd --gid 10001 app \
 && useradd --uid 10001 --gid app --create-home app \
 && mkdir -p /data \
 && chown app:app /data
USER app

ENV PORT=8080 \
    HOST=0.0.0.0 \
    HARAR_FEEDBACK_PATH=/data/translate_suggestions.jsonl

EXPOSE 8080

# urllib instead of curl: the slim image has no curl, and /health is the same
# endpoint the tunnel and the deploy workflow probe.
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8080/health', timeout=3)"

# waitress is the production server; --call uses the create_app factory.
CMD ["waitress-serve", "--call", "--host=0.0.0.0", "--port=8080", "apps.translate.harar_web.server:create_app"]
