# Build from the repository root:  docker build -f server/Dockerfile .
#
# One image, two programs: the Inbox server (web app, API, StudioHub's calls) and the Stalwart
# mail server it runs beside it (mailboxes, IMAP, SMTP). StudioHub runs one container per app,
# so they share this one; Inbox starts Stalwart, keeps it running and stops it for backups.

# 1. The web app
FROM node:22-slim AS web
WORKDIR /web
COPY web/package.json web/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY web/ ./
RUN npm run build

# 2. Stalwart, unmodified, from its own release (AGPL-3.0; licence and source address kept below)
FROM debian:bookworm-slim AS stalwart
ARG STALWART_VERSION=0.16.27
ARG TARGETARCH
RUN apt-get update && apt-get install -y --no-install-recommends ca-certificates curl && rm -rf /var/lib/apt/lists/*
RUN set -eu; \
    case "${TARGETARCH:-amd64}" in \
      amd64) arch=x86_64; sum=3d4548053e7130cdc6288134e28aecc5004f22549cc52a1dbda0ca48ff0b301a ;; \
      arm64) arch=aarch64; sum=215301c8449e3bf8efd4c39cd557dc65dc37ec5bedab47f15c22ef24631100d7 ;; \
      *) echo "No Stalwart build for ${TARGETARCH}" >&2; exit 1 ;; \
    esac; \
    curl -fsSL -o /tmp/stalwart.tgz "https://github.com/stalwartlabs/stalwart/releases/download/v${STALWART_VERSION}/stalwart-${arch}-unknown-linux-gnu.tar.gz"; \
    echo "${sum}  /tmp/stalwart.tgz" | sha256sum -c -; \
    tar -xzf /tmp/stalwart.tgz -C /usr/local/bin stalwart; \
    chmod 755 /usr/local/bin/stalwart; \
    mkdir -p /licence; \
    curl -fsSL -o /licence/LICENSE "https://raw.githubusercontent.com/stalwartlabs/stalwart/v${STALWART_VERSION}/LICENSES/AGPL-3.0-only.txt" \
      || curl -fsSL -o /licence/LICENSE "https://raw.githubusercontent.com/stalwartlabs/stalwart/v${STALWART_VERSION}/LICENSE"; \
    printf 'Stalwart %s, unmodified.\nSource: https://github.com/stalwartlabs/stalwart/tree/v%s\n' \
      "${STALWART_VERSION}" "${STALWART_VERSION}" > /licence/SOURCE

# 3. The Inbox server, serving the API and the web app, and running Stalwart
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    INBOX_DATA_DIR=/data \
    INBOX_WEB_DIR=/app/web \
    INBOX_STALWART_BIN=/usr/local/bin/stalwart

RUN apt-get update && apt-get install -y --no-install-recommends ca-certificates && rm -rf /var/lib/apt/lists/* \
    && useradd --system --uid 10001 --home-dir /app inbox
WORKDIR /app

COPY server/pyproject.toml server/README.md ./server/
COPY server/studioapps/inbox ./server/studioapps/inbox
RUN pip install --no-cache-dir ./server && mkdir -p /data && chown inbox /data
COPY --from=web /web/dist ./web
COPY --from=stalwart /usr/local/bin/stalwart /usr/local/bin/stalwart
COPY --from=stalwart /licence /usr/share/doc/stalwart

USER inbox
VOLUME ["/data"]
# 8080: Inbox (behind Caddy). The mail ports, published as 25, 465, 587 and 993:
EXPOSE 8080 2525 4465 5587 9993

HEALTHCHECK --interval=30s --timeout=3s --start-period=30s \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8080/api/v1/health')"

CMD ["inbox", "serve", "--host", "0.0.0.0", "--port", "8080"]
