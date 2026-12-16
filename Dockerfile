# The demo, in a container: the dashboard, the REST API and the agent's
# commands, on synthetic data, with no accounts or keys from outside.
#
#   docker compose up        then open http://localhost:8000/
#
# Local use only, like the rest of the project: plain HTTP, and the port
# is published on the host's loopback (docs/deployment.md, ADR-0021).
FROM python:3.13-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PYTHONPATH=/app/src \
    COUNTERSIGN_DB=/data/countersign.db

WORKDIR /app

# Exact versions, each checked against its hash.
COPY requirements.lock ./
RUN pip install --require-hashes -r requirements.lock

COPY src ./src
COPY docker/entrypoint.sh /usr/local/bin/countersign-entrypoint

# Not root: the app needs to write its database and nothing else.
RUN chmod 0755 /usr/local/bin/countersign-entrypoint \
    && useradd --system --uid 10001 --home-dir /app countersign \
    && mkdir /data && chown countersign /data
USER countersign
VOLUME /data
EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://localhost:8000/api/v1/health', timeout=3)"]

ENTRYPOINT ["countersign-entrypoint"]
