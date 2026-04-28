# --- builder ---------------------------------------------------------------
FROM python:3.11-slim AS builder

ENV PIP_NO_CACHE_DIR=1 PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1

WORKDIR /app
COPY pyproject.toml README.md ./
COPY src ./src

# Build the wheel and install runtime deps. We install the [redis,s3,api,
# ai,embeddings,github,youtube,ocr] extras so the image is self-contained
# for production. Strip [dev].
RUN pip install --upgrade pip build && \
    python -m build --wheel --outdir /tmp/dist && \
    pip install /tmp/dist/*.whl "socialvault[redis,s3,api,ai,embeddings,github,youtube]"

# --- runtime ---------------------------------------------------------------
FROM python:3.11-slim AS runtime

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1

# Tesseract is required by the OCR codepath in ImageProcessor; lightweight
# install means OCR works out of the box on the processing pool.
RUN apt-get update && apt-get install -y --no-install-recommends \
      tesseract-ocr \
      ca-certificates \
    && rm -rf /var/lib/apt/lists/*

# Create a non-root user. Workers MUST not run as root in production.
RUN useradd --uid 10001 --create-home --shell /usr/sbin/nologin app
USER app
WORKDIR /home/app

COPY --from=builder /usr/local/lib/python3.11/site-packages /usr/local/lib/python3.11/site-packages
COPY --from=builder /usr/local/bin/socialvault /usr/local/bin/socialvault

ENV VAULT_ROOT=/vault \
    LOG_FORMAT=json \
    LOG_LEVEL=INFO

# Worker entrypoints are chosen via command — the same image runs as
# ingestion-worker, processing-worker, or API server depending on `cmd`.
ENTRYPOINT ["socialvault"]
CMD ["status", "--user", "default"]
