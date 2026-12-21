# syntax=docker/dockerfile:1
FROM python:3.13-slim

LABEL maintainer="Etymology Knowledge Graph Studio"
LABEL description="Graph-Native English Etymology Dictionary (SQLite FTS5 + Markdown Vault + Neural Edge-TTS)"

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONUTF8=1 \
    TZ=Asia/Ho_Chi_Minh \
    ETYMOLOGY_HOST=0.0.0.0 \
    ETYMOLOGY_PORT=8765 \
    ETYMOLOGY_VAULT_DIR=/app/vault \
    ETYMOLOGY_DB_PATH=/app/.cache/etymology_graph.sqlite \
    ETYMOLOGY_WATCHER_INTERVAL=1.0 \
    ETYMOLOGY_VOICE_US=en-US-AndrewNeural \
    ETYMOLOGY_VOICE_UK=en-GB-SoniaNeural

WORKDIR /app

# Install CA certificates & timezone data for HTTPS/WSS (Edge-TTS, Wikimedia, Openverse, Pexels, Pixabay)
RUN apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates tzdata \
    && rm -rf /var/lib/apt/lists/*

# Install Python runtime dependencies first for optimal Docker layer caching
COPY requirements.txt ./
RUN pip install --no-cache-dir --upgrade pip \
    && pip install --no-cache-dir -r requirements.txt

# Copy application code & default seed Vault (overridden when ./vault is bind-mounted in docker-compose)
COPY backend ./backend
COPY mcp_server ./mcp_server
COPY frontend ./frontend
COPY scripts ./scripts
COPY vault ./vault
COPY VERSION ./VERSION
COPY README.md ./README.md

RUN mkdir -p /app/.cache /app/vault

EXPOSE 8765

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD python -c "import os, urllib.request; port = os.environ.get('ETYMOLOGY_PORT', '8765'); urllib.request.urlopen(f'http://127.0.0.1:{port}/api/health', timeout=4).read()" || exit 1

CMD ["python", "backend/api_server.py"]
