# Immagine opzionale (la v1 gira senza Docker). Costruzione dalla cartella del progetto:
#   docker build -f deploy/docker/Dockerfile -t budget .
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 \
    BUDGET_CONFIG_DIR=/config BUDGET_DATA_DIR=/data TZ=Europe/Rome

RUN useradd --create-home --uid 10001 budget \
 && mkdir -p /config /data && chown budget:budget /config /data

WORKDIR /app
COPY pyproject.toml README.md ./
COPY src ./src
RUN pip install --no-cache-dir . && rm -rf /root/.cache

USER budget
VOLUME ["/config", "/data"]
EXPOSE 8766
HEALTHCHECK --interval=60s --timeout=5s CMD python -c "import urllib.request,sys; urllib.request.urlopen('http://127.0.0.1:8766/healthz', timeout=4)" || exit 1
CMD ["budget", "web"]
