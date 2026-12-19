FROM node:22-bookworm-slim AS ui
WORKDIR /ui
COPY frontend/package*.json ./
RUN npm ci
COPY frontend/ ./
RUN npm run build

FROM python:3.12-slim-bookworm
ENV PYTHONUNBUFFERED=1 PLAYWRIGHT_BROWSERS_PATH=/opt/browsers PHOENIX_BROWSER=chromium
WORKDIR /app
COPY backend/requirements.txt /tmp/backend.txt
COPY phoenix_v6/requirements.txt /tmp/concert.txt
RUN apt-get update && apt-get install -y --no-install-recommends redis-server tini \
 && pip install --no-cache-dir -r /tmp/backend.txt -r /tmp/concert.txt \
 && python -m playwright install --with-deps chromium \
 && chmod -R a+rX /opt/browsers && useradd -m phoenix && chown phoenix /app
COPY backend/ backend/
COPY phoenix_v5/ phoenix_v5/
COPY phoenix_v6/ phoenix_v6/
COPY --from=ui /ui/dist frontend/dist
COPY deployment/start.py deployment/start.py
USER phoenix
ENTRYPOINT ["/usr/bin/tini","-g","--","python","-m","deployment.start"]
