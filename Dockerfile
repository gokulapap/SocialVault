# --- builder ---------------------------------------------------------------
FROM python:3.11-slim AS builder

ENV PIP_NO_CACHE_DIR=1 PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1

WORKDIR /app
COPY pyproject.toml README.md ./
COPY src ./src

RUN pip install --upgrade pip build && \
    python -m build --wheel --outdir /tmp/dist && \
    pip install /tmp/dist/*.whl redis boto3

# --- runtime ---------------------------------------------------------------
FROM python:3.11-slim AS runtime

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1

RUN apt-get update && apt-get install -y --no-install-recommends \
      ca-certificates \
    && rm -rf /var/lib/apt/lists/*

# Workers and MCP server MUST not run as root in production.
RUN useradd --uid 10001 --create-home --shell /usr/sbin/nologin app && \
    mkdir -p /vault && chown app:app /vault
USER app
WORKDIR /home/app

COPY --from=builder /usr/local/lib/python3.11/site-packages /usr/local/lib/python3.11/site-packages
COPY --from=builder /usr/local/bin/socialvault     /usr/local/bin/socialvault
COPY --from=builder /usr/local/bin/socialvault-mcp /usr/local/bin/socialvault-mcp

ENV VAULT_ROOT=/vault \
    LOG_FORMAT=json \
    LOG_LEVEL=INFO

# Container can run either the ingestion worker or the MCP server. Default
# to MCP serve so the image is useful out of the box.
ENTRYPOINT ["socialvault-mcp"]
