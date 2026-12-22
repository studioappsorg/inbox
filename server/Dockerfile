# Build from the repository root:  docker build -f server/Dockerfile .
#
# One image, two programs: the Inbox server (web app, API, StudioHub's calls) and the Stalwart
# mail server it runs beside it (mailboxes, IMAP, SMTP). StudioHub runs one container per app,
# so they share this one; Inbox starts Stalwart, keeps it running and stops it for backups.

# The first stages only build or download files, so they run on the building machine's own kind of
# processor (BUILDPLATFORM) whichever the image is for: far quicker than imitating the other.

# 1. The web app
FROM --platform=$BUILDPLATFORM node:22-slim AS web
WORKDIR /web
COPY web/package.json web/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY web/ ./
RUN npm run build

# 2. Stalwart, unmodified, from its own release (AGPL-3.0; licence and source address kept below)
FROM --platform=$BUILDPLATFORM debian:bookworm-slim AS stalwart
ARG STALWART_VERSION=1.3.2
ARG TARGETARCH
RUN apt-get update && apt-get install -y --no-install-recommends ca-certificates curl && rm -rf /var/lib/apt/lists/*
RUN set -eu; \
    case "${TARGETARCH:-amd64}" in \
      amd64) arch=x86_64; sum=93f67daa04f446db3ed077549e116f0aa8cd25e23fc8d26616fcfcdc5c56aa45 ;; \
      arm64) arch=aarch64; sum=b5d5b44c1280932595ca14d01ce7114dff4c6c5a51c52fc487ef7a63cbf916f9 ;; \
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
FROM --platform=$BUILDPLATFORM debian:bookworm-slim AS migrate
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

# 2c. What the server needs from PyPI, as a list of its own: the layer that installs it (minutes, for
#     ARM) is then kept between releases until the list changes, not just the version beside it
FROM --platform=$BUILDPLATFORM python:3.12-slim AS needs
COPY server/pyproject.toml /
RUN python -c "import tomllib; print(*tomllib.load(open('/pyproject.toml', 'rb'))['project']['dependencies'], sep='\n')" > /requirements.txt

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

COPY --from=needs /requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt "setuptools>=69"
COPY server/pyproject.toml server/README.md ./server/
COPY server/studioapps/inbox ./server/studioapps/inbox
RUN pip install --no-cache-dir --no-deps --no-build-isolation ./server && mkdir -p /data && chown inbox /data
COPY --from=web /web/dist ./web
COPY --from=stalwart /usr/local/bin/stalwart /usr/local/bin/stalwart
COPY --from=stalwart /licence /usr/share/doc/stalwart
COPY --from=stalwart /spam-filter-rules.json.gz /usr/share/inbox/spam-filter-rules.json.gz
COPY --from=migrate /usr/local/bin/stalwart-migrate /usr/local/bin/stalwart-migrate
COPY --from=migrate /licence /usr/share/doc/stalwart-migrate

USER inbox
VOLUME ["/data"]
# 8080: Inbox (behind Caddy). The mail ports, published as 25, 465, 587 and 993:
EXPOSE 8080 2525 4465 5587 9993

HEALTHCHECK --interval=30s --timeout=3s --start-period=30s \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8080/api/v1/health')"

CMD ["inbox", "serve", "--host", "0.0.0.0", "--port", "8080"]
