# syntax=docker/dockerfile:1
FROM node:26.13.0-trixie-slim AS frontend
WORKDIR /build/frontend
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY frontend/ ./
RUN npx vite build

FROM python:3.13-slim-trixie AS backend
ENV UV_LINK_MODE=copy UV_PROJECT_ENVIRONMENT=/app/.venv
RUN pip install --no-cache-dir uv==0.13.6
WORKDIR /app
COPY backend/pyproject.toml backend/uv.lock ./
RUN uv sync --frozen --no-dev

FROM python:3.13-slim-trixie
ARG FRAMEFLOW_VERSION=1.1.0
ARG FRAMEFLOW_BUILD_COMMIT=unknown
LABEL org.opencontainers.image.title="FrameFlow" \
      org.opencontainers.image.description="Self-hosted, local-first streaming for authorized media" \
      org.opencontainers.image.version="${FRAMEFLOW_VERSION}" \
      org.opencontainers.image.revision="${FRAMEFLOW_BUILD_COMMIT}"
RUN apt-get update \
    && apt-get install -y --no-install-recommends ffmpeg curl \
    && rm -rf /var/lib/apt/lists/* \
    && useradd --create-home --uid 1000 frameflow \
    && install -d -o frameflow -g frameflow /data \
    && printf '#!/bin/sh\nexec python -m app.cli "$@"\n' > /usr/local/bin/frameflow \
    && chmod 755 /usr/local/bin/frameflow
WORKDIR /app
COPY --from=backend /app/.venv ./.venv
COPY backend/alembic ./alembic
COPY backend/alembic.ini ./
COPY backend/app ./app
COPY --from=frontend /build/frontend/dist ./static
ENV PATH=/app/.venv/bin:$PATH \
    PYTHONUNBUFFERED=1 \
    APP_ENV=production \
    APP_HOST=0.0.0.0 \
    APP_IN_CONTAINER=true \
    APP_DATA_DIR=/data \
    FRONTEND_DIST=/app/static \
    FRAMEFLOW_BUILD_COMMIT=${FRAMEFLOW_BUILD_COMMIT}
USER frameflow
VOLUME /data
EXPOSE 8096
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD curl -fsS http://127.0.0.1:8096/api/v1/health/live || exit 1
CMD ["uvicorn", "app.asgi:app", "--host", "0.0.0.0", "--port", "8096", "--no-access-log", "--no-server-header"]
