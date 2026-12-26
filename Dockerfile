FROM python:3.12-slim-bookworm

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    TAKTVIEW_HOST=0.0.0.0 \
    TAKTVIEW_PORT=8000 \
    TAKTVIEW_CONFIG=/app/data/config.yaml

WORKDIR /app

RUN apt-get update \
    && apt-get install -y --no-install-recommends libglib2.0-0 ffmpeg \
    && rm -rf /var/lib/apt/lists/* \
    && useradd --system --uid 10001 --home /app --shell /usr/sbin/nologin taktview

COPY pyproject.toml README.md LICENSE ./
COPY src ./src
COPY config.example.yaml ./
COPY docker/entrypoint.sh /entrypoint.sh

RUN pip install --no-cache-dir . \
    && chmod +x /entrypoint.sh \
    && mkdir -p /app/data /app/models \
    && chown -R taktview:taktview /app

USER taktview
EXPOSE 8000
VOLUME ["/app/data"]
ENTRYPOINT ["/entrypoint.sh"]
