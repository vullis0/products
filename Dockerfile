FROM node:22-alpine AS frontend-builder

WORKDIR /build/frontend
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci
COPY frontend/ ./
RUN npm run build

FROM python:3.11-slim-bookworm AS runtime

ARG PIP_INDEX_URL=https://mirrors.aliyun.com/pypi/simple/

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    CASE_ANALYSIS_CONCURRENCY=2 \
    CASE_ANALYSIS_ITEM_CONCURRENCY=2 \
    PORT=8000

RUN sed -i \
      -e 's|http://deb.debian.org/debian-security|https://mirrors.aliyun.com/debian-security|g' \
      -e 's|http://deb.debian.org/debian|https://mirrors.aliyun.com/debian|g' \
      /etc/apt/sources.list.d/debian.sources \
    && apt-get update \
    && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
      ca-certificates curl libglib2.0-0 libgomp1 libreoffice-writer \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY requirements.workstation.txt ./
RUN python -m pip install --no-cache-dir -r requirements.workstation.txt --index-url "${PIP_INDEX_URL}" \
    && python -m pip install --no-cache-dir --no-deps "rapidocr-onnxruntime==1.4.4" \
      --index-url "${PIP_INDEX_URL}"

RUN groupadd --gid 10001 app \
    && useradd --uid 10001 --gid app --home-dir /app --no-create-home app \
    && install -d -o app -g app /app/data /app/tmp /app/output

COPY --chown=10001:10001 server/ ./server/
COPY --chown=10001:10001 crawler/ ./crawler/
COPY --chown=10001:10001 config/ ./config/
COPY --from=frontend-builder --chown=10001:10001 /build/frontend/dist/ ./web/

USER 10001:10001
EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=60s --retries=3 \
    CMD curl --fail --silent http://127.0.0.1:8000/api/health >/dev/null || exit 1

CMD ["sh", "-c", "exec uvicorn server.main:app --host 0.0.0.0 --port ${PORT:-8000}"]
