# One container for Cloud Run: FastAPI serves the API and the built React app.
# Build for linux/amd64 (Cloud Build does this; see deploy/deploy.sh).

# ---- Stage 1: build the frontend ------------------------------------------------------------
FROM node:20.18.1-alpine3.20 AS web
WORKDIR /web
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY frontend/index.html frontend/vite.config.js ./
COPY frontend/src ./src
RUN npm run build

# ---- Stage 2: the runtime image -------------------------------------------------------------
FROM python:3.12.8-slim-bookworm AS app
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PORT=8080 \
    STATIC_DIR=/app/static \
    APP_STORE=bigquery
# All app data is in BigQuery (vulcan_app, vulcan_app_secure); the container keeps no state (ARC-003, 10 Dec 2026).

COPY backend/requirements.txt /app/backend/requirements.txt
RUN pip install --no-cache-dir -r /app/backend/requirements.txt

COPY backend/main.py /app/backend/main.py
COPY backend/app /app/backend/app
COPY backend/config /app/backend/config
COPY --from=web /web/dist /app/static

RUN useradd --system --uid 10001 --no-create-home vulcan
USER vulcan
WORKDIR /app/backend
CMD ["sh", "-c", "exec uvicorn main:app --host 0.0.0.0 --port ${PORT:-8080} --proxy-headers --forwarded-allow-ips=*"]
