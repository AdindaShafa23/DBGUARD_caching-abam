# DBGuard API + monitoring agent image (the same image runs both services).
# Build context is the repository root so the k6 script can be included.
FROM python:3.12-slim

ARG K6_VERSION=0.54.0
# Set automatically by BuildKit: amd64 on Intel/AMD, arm64 on Apple Silicon / ARM servers
ARG TARGETARCH=amd64
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1

RUN apt-get update \
 && apt-get install -y --no-install-recommends curl ca-certificates postgresql-client \
 && curl -fsSL "https://github.com/grafana/k6/releases/download/v${K6_VERSION}/k6-v${K6_VERSION}-linux-${TARGETARCH}.tar.gz" \
    | tar -xz -C /tmp \
 && mv "/tmp/k6-v${K6_VERSION}-linux-${TARGETARCH}/k6" /usr/local/bin/k6 \
 && k6 version \
 && rm -rf /tmp/k6-* /var/lib/apt/lists/*

WORKDIR /app/backend
COPY backend/requirements.txt .
RUN pip install -r requirements.txt

COPY backend/ /app/backend/
COPY testing/k6/ /app/testing/k6/
COPY scripts/ /app/scripts/
RUN mkdir -p /app/testing/reports
COPY backend/docker-entrypoint.sh /usr/local/bin/docker-entrypoint.sh
# strip Windows CRLF line endings in case the repo was checked out on Windows
RUN sed -i 's/\r$//' /usr/local/bin/docker-entrypoint.sh && chmod +x /usr/local/bin/docker-entrypoint.sh \
 && useradd --create-home --uid 10001 dbguard && chown -R dbguard /app
USER dbguard

ENV K6_SCRIPT=/app/testing/k6/dbguard.js
EXPOSE 8000
ENTRYPOINT ["docker-entrypoint.sh"]
CMD ["api"]
