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
ARG STALWART_VERSION=1.3.1
ARG TARGETARCH
RUN apt-get update && apt-get install -y --no-install-recommends ca-certificates curl && rm -rf /var/lib/apt/lists/*
RUN set -eu; \
    case "${TARGETARCH:-amd64}" in \
      amd64) arch=x86_64; sum=9a6cfd249d047ba7e0a13c9b12590beac29a44d1ae286aaf9e08ac8d4df69bb7 ;; \
      arm64) arch=aarch64; sum=8a99f0144a381580b3e613147dbf935d6f094aed515b4a6eff66c49d5c22f677 ;; \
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
# The spam filter's rules (MIT or Apache-2.0), pinned: Stalwart reads them from the image instead of
# fetching the latest from GitHub as it starts (INBOX_SPAM_RULES, studioapps/inbox/stalwart/admin.py).
ARG SPAM_RULES_VERSION=3.0.8
ARG SPAM_RULES_SHA256=32d1f4da4851ad312fd47c803a0735094d664aa6ab240eca3e748d182f8f1735
RUN set -eu; \
    curl -fsSL -o /spam-filter-rules.json.gz \
      "https://github.com/stalwartlabs/spam-filter/releases/download/v${SPAM_RULES_VERSION}/spam-filter-rules.json.gz"; \
    echo "${SPAM_RULES_SHA256}  /spam-filter-rules.json.gz" | sha256sum -c -

# 2b. stalwart-migrate, unmodified (AGPL-3.0): moves a Stalwart 0.16 store to 1.x, once, when an
#     install from before Inbox 0.15 first starts (studioapps/inbox/stalwart/upgrade.py)
FROM debian:bookworm-slim AS migrate
ARG MIGRATE_VERSION=1.1.0
ARG TARGETARCH
RUN apt-get update && apt-get install -y --no-install-recommends ca-certificates curl xz-utils && rm -rf /var/lib/apt/lists/*
RUN set -eu; \
    case "${TARGETARCH:-amd64}" in \
      amd64) arch=x86_64; sum=27418dfa23e293d63f6f96adb1ee933fef09e6331e46f47545aa696f12b8f622 ;; \
      arm64) arch=aarch64; sum=136b99fd2b0ccc38ebda8a88e7827d5ac14ba54f38eceb76f5846020dc0b9288 ;; \
      *) echo "No stalwart-migrate build for ${TARGETARCH}" >&2; exit 1 ;; \
    esac; \
    name="stalwart-migrate-${arch}-unknown-linux-gnu"; \
    curl -fsSL -o /tmp/m.tar.xz "https://github.com/stalwartlabs/stalwart-migrate/releases/download/v${MIGRATE_VERSION}/${name}.tar.xz"; \
    echo "${sum}  /tmp/m.tar.xz" | sha256sum -c -; \
    tar -xJf /tmp/m.tar.xz -C /tmp; \
    install -m 0755 "/tmp/${name}/stalwart-migrate" /usr/local/bin/stalwart-migrate; \
    mkdir -p /licence; cp "/tmp/${name}/LICENSES/AGPL-3.0-only.txt" /licence/LICENSE; \
    printf 'stalwart-migrate %s, unmodified.\nSource: https://github.com/stalwartlabs/stalwart-migrate/tree/v%s\n' \
      "${MIGRATE_VERSION}" "${MIGRATE_VERSION}" > /licence/SOURCE

# 2c. Vaultwarden, unmodified (AGPL-3.0), for Passwords (studioapps/inbox/passwords.py): its own
#     release image, whose program is built for musl and needs nothing else, and Bitwarden's web
#     vault as Vaultwarden ships it.
FROM docker.io/vaultwarden/server:1.37.5-alpine@sha256:bbe684a02d6b0db54256ff88eac9754f4519284a7b26314afc241fd7d0918191 AS vaultwarden

# 3. The Inbox server, serving the API and the web app, and running Stalwart
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    INBOX_DATA_DIR=/data \
    INBOX_WEB_DIR=/app/web \
    INBOX_STALWART_BIN=/usr/local/bin/stalwart \
    INBOX_VAULTWARDEN_BIN=/usr/local/bin/vaultwarden \
    INBOX_VAULTWARDEN_WEB=/usr/share/vaultwarden/web-vault

RUN apt-get update && apt-get install -y --no-install-recommends ca-certificates && rm -rf /var/lib/apt/lists/* \
    && useradd --system --uid 10001 --home-dir /app inbox
WORKDIR /app

COPY server/pyproject.toml server/README.md ./server/
COPY server/studioapps/inbox ./server/studioapps/inbox
RUN pip install --no-cache-dir ./server && mkdir -p /data && chown inbox /data
COPY --from=web /web/dist ./web
COPY --from=stalwart /usr/local/bin/stalwart /usr/local/bin/stalwart
COPY --from=stalwart /licence /usr/share/doc/stalwart
COPY --from=stalwart /spam-filter-rules.json.gz /usr/share/inbox/spam-filter-rules.json.gz
COPY --from=migrate /usr/local/bin/stalwart-migrate /usr/local/bin/stalwart-migrate
COPY --from=migrate /licence /usr/share/doc/stalwart-migrate
COPY --from=vaultwarden /vaultwarden /usr/local/bin/vaultwarden
COPY --from=vaultwarden /web-vault /usr/share/vaultwarden/web-vault
RUN mkdir -p /usr/share/doc/vaultwarden && printf 'Vaultwarden 1.37.5, unmodified (AGPL-3.0).\nSource: https://github.com/dani-garcia/vaultwarden/tree/1.37.5\nWeb vault: https://github.com/dani-garcia/bw_web_builds (GPL-3.0)\n' > /usr/share/doc/vaultwarden/SOURCE

USER inbox
VOLUME ["/data"]
# 8080: Inbox (behind Caddy). The mail ports, published as 25, 465, 587 and 993:
EXPOSE 8080 2525 4465 5587 9993

HEALTHCHECK --interval=30s --timeout=3s --start-period=30s \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8080/api/v1/health')"

CMD ["inbox", "serve", "--host", "0.0.0.0", "--port", "8080"]
