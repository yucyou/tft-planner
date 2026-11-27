FROM node:24-bookworm-slim AS web
WORKDIR /build
COPY web/package*.json ./
RUN npm ci
COPY web/ ./
RUN npm run build

FROM python:3.13-slim-bookworm
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 TFT_DATA_DIR=/data TFT_WEB_DIR=/opt/tft/web
WORKDIR /opt/tft
COPY backend/requirements.txt /opt/tft/requirements.txt
RUN pip install --no-cache-dir -r requirements.txt \
    && groupadd --gid 1000 tft && useradd --uid 1000 --gid 1000 --no-create-home tft \
    && mkdir /data && chown 1000:1000 /data
COPY backend/app /opt/tft/app
COPY --from=web /build/dist /opt/tft/web
USER 1000:1000
EXPOSE 8787
CMD ["python", "-m", "app", "serve", "--host", "0.0.0.0", "--port", "8787"]
