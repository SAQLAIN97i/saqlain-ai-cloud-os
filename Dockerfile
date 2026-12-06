FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app \
    HOME=/tmp

RUN apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates ffmpeg \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY requirements-mcp.txt requirements-runtime.txt ./
RUN python -m pip install --no-cache-dir --upgrade pip \
    && python -m pip install --no-cache-dir -r requirements-runtime.txt

RUN useradd --system --create-home --uid 10001 app \
    && mkdir -p /var/lib/saqlain-ai-cloud-os /workspace \
    && chown -R app:app /var/lib/saqlain-ai-cloud-os /workspace /app

COPY --chown=app:app src ./src
COPY --chown=app:app web ./web
COPY --chown=app:app docs ./docs

USER app
EXPOSE 8080
ENV PORT=8080 \
    WSGI_APP=src.deployment.workspace_api:application \
    WEB_CONCURRENCY=1 \
    WEB_THREADS=4 \
    WEB_TIMEOUT=120
CMD ["sh", "-c", "exec gunicorn --bind 0.0.0.0:$PORT --workers $WEB_CONCURRENCY --threads $WEB_THREADS --timeout $WEB_TIMEOUT $WSGI_APP"]
