# Worker image — same codebase, different entrypoint (spec §12).
FROM python:3.12-slim AS base

RUN apt-get update \
    && apt-get install -y --no-install-recommends build-essential curl \
    # WeasyPrint renders PDFs — needs pango/cairo/gdk-pixbuf at runtime
    libpango-1.0-0 libpangocairo-1.0-0 libgdk-pixbuf-2.0-0 shared-mime-info \
    && rm -rf /var/lib/apt/lists/*

COPY apps/api/pyproject.toml /app/pyproject.toml
COPY apps/api/src /app/src
COPY apps/worker/worker.py /app/worker.py

WORKDIR /app

# .[worker] pulls WeasyPrint + boto3 — the lazy-imported runtime deps the
# documents.* jobs need (render.py / storage.py raise without them)
RUN pip install --no-cache-dir ".[worker]"

WORKDIR /app

CMD ["python", "worker.py"]