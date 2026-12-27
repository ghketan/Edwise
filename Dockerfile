FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    MALLOC_ARENA_MAX=2

WORKDIR /app

COPY backend/requirements.txt ./requirements.txt
# Keep Pillow's runtime libraries and remove the tools and headers used to build it.
RUN apt-get update && apt-get install -y --no-install-recommends \
        build-essential libjpeg-dev zlib1g-dev libjpeg62-turbo zlib1g \
    && pip install --no-cache-dir -r requirements.txt \
    && apt-get purge -y --auto-remove build-essential libjpeg-dev zlib1g-dev \
    && rm -rf /var/lib/apt/lists/*

# Application source only (see .dockerignore: no .git, .env files, databases or uploads)
COPY backend ./backend

# Run as an unprivileged user; keep application source and approved ML artifacts read-only (root-owned).
# Grant write permissions ONLY to explicit runtime data directories (uploads, exports, training output).
RUN useradd --system --uid 10001 --home-dir /app --shell /usr/sbin/nologin app \
    && mkdir -p /app/backend/uploads /app/backend/exports /var/lib/edwise/training \
    && chown -R root:root /app \
    && chmod -R a-w /app/backend/app/ml_engine/artifacts \
    && chown -R app:app /app/backend/uploads /app/backend/exports /var/lib/edwise/training
ENV MODEL_TRAINING_OUTPUT_DIR=/var/lib/edwise/training
USER app

# Render assigns $PORT; default for local runs.
ENV PORT=8000
EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=60s \
  CMD python -c "import os,urllib.request; urllib.request.urlopen('http://127.0.0.1:%s/ready' % os.environ.get('PORT','8000'), timeout=4)"

# Demo accounts are only seeded when DEMO_MODE=true. A failed seed stops the demo release.
CMD ["sh", "-c", "case \"${DEMO_MODE:-}\" in true|True|TRUE|1) python -m backend.seed_data || exit 1;; esac; exec uvicorn backend.app.main:app --host 0.0.0.0 --port ${PORT:-8000}"]
