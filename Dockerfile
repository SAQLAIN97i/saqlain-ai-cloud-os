FROM python:3.12-slim-bookworm

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    SAQLAIN_DATA_DIR=/var/lib/saqlain-ai-cloud-os

RUN apt-get update \
    && apt-get install -y --no-install-recommends ffmpeg ca-certificates \
    && rm -rf /var/lib/apt/lists/* \
    && groupadd --system --gid 10001 saqlain \
    && useradd --system --uid 10001 --gid saqlain --home-dir /app --no-create-home saqlain \
    && mkdir -p /app /var/lib/saqlain-ai-cloud-os /workspaces \
    && chown -R saqlain:saqlain /app /var/lib/saqlain-ai-cloud-os /workspaces

WORKDIR /app
COPY requirements-mcp.txt requirements-deploy.txt ./
RUN python -m pip install --upgrade pip \
    && python -m pip install -r requirements-deploy.txt
COPY --chown=saqlain:saqlain . .

USER saqlain
EXPOSE 8000 8001
CMD ["gunicorn", "--bind", "0.0.0.0:8000", "--workers", "1", "--threads", "8", "--timeout", "120", "src.deployment.workspace_api:application"]
