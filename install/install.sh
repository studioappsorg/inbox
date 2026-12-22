#!/usr/bin/env bash
# Inbox installer: https://github.com/studioappsorg/inbox
#
#   curl -fsSL https://getstudioapps.com/inbox | sudo bash
#
# On a fresh Ubuntu or Debian server, this:
#   1. installs Docker (if it isn't there),
#   2. checks your domain points at this server (and says which mail records to add),
#   3. sets up the server's shared Caddy (the `studioapps` command, from studio-edge),
#      which every Studio app on the server uses. It holds ports 80 and 443 and gets and
#      renews each app's HTTPS certificate, so other Studio apps can share the server,
#   4. runs Inbox behind it, with its mail server on ports 25, 465, 587 and 993, and adds an
#      `inbox` command for updates, backups and
#      logs, and a daily backup.
#
# Running it again is safe: it keeps your data and settings and updates the setup.
#
# Options (all optional; you're asked for anything missing):
#   --domain inbox.example.com   the address Inbox will live at
#   --mail-domain example.com    your email domain (after the @); the mail server is mail.<it>
#   --email you@example.com     for certificate expiry notices from Let's Encrypt
#   --dir DIR                   where it's installed (default /opt/studioapps/inbox)
#   --image IMAGE               the Inbox container image to run
#   --edge-script FILE          install the shared Caddy's script from this file, not GitHub
#   --caddy-extra TEXT          extra lines for Inbox's site in Caddy, e.g. "tls internal"
#   --yes                       don't ask questions (needs --domain)
#   --skip-dns-check            don't check the domain points here
#   --no-website                don't serve a website at the email domain (example.com)
#   --website                   serve it even if the check can't see the domain point here
#   --no-encrypt                on a new server, don't put the data on an encrypted volume
#   --dry-run                   write the files, but don't install or start anything
#
# Copyright (c) 2026 Gavin Melhuish
# MIT License; see LICENSE in the project root.
# SPDX-License-Identifier: MIT

# Plain `sh` (dash on Ubuntu) can't run this script. Say so before it trips over Bash syntax.
if [ -z "${BASH_VERSION:-}" ]; then
  echo "Inbox's installer needs bash. Run it like this:" >&2
  echo "  curl -fsSL https://getstudioapps.com/inbox | sudo bash" >&2
  exit 1
fi

set -Eeuo pipefail
# Never stop silently: say where it went wrong.
trap 'printf "\nError: the installer stopped unexpectedly (line %s). Please report this, with the output above.\n" "$LINENO" >&2' ERR

# Until 1.0 the newest release; from 1.0, the major version (`:1`), so a future 2.0
# with breaking changes never arrives through `inbox update` by surprise.
DEFAULT_IMAGE="ghcr.io/studioappsorg/inbox:latest"
DEFAULT_DIR="/opt/studioapps/inbox"
APP_UID=10001  # the container's inbox user

# The shared Caddy's script (studio-edge), pinned to the version this installer was tested
# with. To move to a newer one, run install/server-test.sh with it, then change both values.
EDGE_VERSION="0.2.1"
EDGE_SHA256="9b5da4674cccadb4893105eb1374846da9e47d8478e35572f432007d5b7619ec"
EDGE_URL="https://github.com/studioappsorg/studio-edge/releases/download/v$EDGE_VERSION/edge-$EDGE_VERSION.sh"
# Fixed by studio-edge: the shared Caddy is always at 172.31.250.2 on the studioapps network.
EDGE_DIR="${STUDIOAPPS_EDGE_DIR:-/opt/studioapps/edge}"
SITE_NAME="inbox"
APP_HOST="inbox-app"

# Everything runs from main(), at the very end, so a half-downloaded script does nothing.

bold=""; dim=""; red=""; green=""; reset=""
if [ -t 1 ]; then
  bold=$'\e[1m'; dim=$'\e[2m'; red=$'\e[31m'; green=$'\e[32m'; reset=$'\e[0m'
fi

say()  { printf '%s\n' "$*"; }
step() { printf '\n%s==> %s%s\n' "$bold" "$*" "$reset"; }
ok()   { printf '%s✓%s %s\n' "$green" "$reset" "$*"; }
warn() { printf '%s!%s %s\n' "$red" "$reset" "$*" >&2; }
die()  { printf '\n%sError:%s %s\n' "$red" "$reset" "$*" >&2; exit 1; }

# Questions read from the terminal, because stdin is this script when piped from curl.
has_tty() { [ -r /dev/tty ] && [ -w /dev/tty ] && { : < /dev/tty; } 2>/dev/null; }
ask() {
  local prompt=$1 default=${2:-} answer
  if [ -n "$default" ]; then prompt="$prompt [$default]"; fi
  printf '%s: ' "$prompt" > /dev/tty
  IFS= read -r answer < /dev/tty || answer=""
  printf '%s' "${answer:-$default}"
}

valid_domain() {
  [[ $1 =~ ^([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$ ]]
}

usage() { sed -n '2,26p' "$0" 2>/dev/null | sed 's/^# \{0,1\}//'; }

# ---------------------------------------------------------------------------

parse_args() {
  DOMAIN=""; MAIL_DOMAIN=""; ACME_EMAIL=""; DIR="$DEFAULT_DIR"; IMAGE=""; YES=0; DRY_RUN=0; SKIP_DNS=0; NO_ENCRYPT=0
  EDGE_SCRIPT=""; CADDY_EXTRA=""; WEBSITE=auto; SITE_HOSTS=""
  while [ $# -gt 0 ]; do
    case $1 in
      --domain) DOMAIN=${2:-}; shift 2 ;;
      --mail-domain) MAIL_DOMAIN=${2:-}; shift 2 ;;
      --email) ACME_EMAIL=${2:-}; shift 2 ;;
      --dir) DIR=${2:-}; shift 2 ;;
      --image) IMAGE=${2:-}; shift 2 ;;
      --edge-script) EDGE_SCRIPT=${2:-}; shift 2 ;;
      --caddy-extra) CADDY_EXTRA=${2:-}; shift 2 ;;
      --yes|-y) YES=1; shift ;;
      --skip-dns-check) SKIP_DNS=1; shift ;;
      --no-website) WEBSITE=off; shift ;;
      --website) WEBSITE=on; shift ;;
      --no-encrypt) NO_ENCRYPT=1; shift ;;
      --dry-run) DRY_RUN=1; shift ;;
      --help|-h) usage; exit 0 ;;
      *) die "Unknown option: $1 (try --help)" ;;
    esac
  done
  DOMAIN=$(printf '%s' "$DOMAIN" | tr '[:upper:]' '[:lower:]' | sed 's|^https\{0,1\}://||; s|/.*$||')
  MAIL_DOMAIN=$(printf '%s' "$MAIL_DOMAIN" | tr '[:upper:]' '[:lower:]' | sed 's|^@||')
  DIR=${DIR%/}
  [ -n "$DIR" ] && [ "$DIR" != "/" ] || die "--dir needs a folder, e.g. --dir /opt/studioapps/inbox"
  if [ -n "$EDGE_SCRIPT" ] && [ ! -f "$EDGE_SCRIPT" ]; then die "No such file: $EDGE_SCRIPT"; fi
}

load_existing() {
  # Re-running: keep what was chosen last time unless told otherwise.
  if [ -f "$DIR/.env" ]; then
    local key value
    while IFS='=' read -r key value; do
      case $key in
        INBOX_DOMAIN) [ -n "$DOMAIN" ] || DOMAIN=$value ;;
        INBOX_MAIL_DOMAIN) [ -n "$MAIL_DOMAIN" ] || MAIL_DOMAIN=$value ;;
        ACME_EMAIL) [ -n "$ACME_EMAIL" ] || ACME_EMAIL=$value ;;
        INBOX_IMAGE) [ -n "$IMAGE" ] || IMAGE=$value ;;
        INBOX_SITE_HOSTS) [ "$WEBSITE" = off ] || [ -z "$value" ] || { [ "$WEBSITE" = on ] || WEBSITE=kept; PREVIOUS_SITE_HOSTS=$value; } ;;
      esac
    done < "$DIR/.env"
    EXISTING=1
  else
    EXISTING=0
  fi
  [ -n "$IMAGE" ] || IMAGE=$DEFAULT_IMAGE
}

check_system() {
  step "Checking this server"
  [ "$(uname -s)" = "Linux" ] || die "Inbox installs on Linux servers."
  if [ "$DRY_RUN" -eq 0 ] && [ "$(id -u)" -ne 0 ]; then
    die "Run it as root: curl -fsSL https://getstudioapps.com/inbox | sudo bash"
  fi
  case $(uname -m) in
    x86_64|amd64|aarch64|arm64) ;;
    *) die "This processor ($(uname -m)) isn't supported. Use a 64-bit Intel/AMD or ARM server." ;;
  esac
  local memory_mb disk_mb
  memory_mb=$(awk '/MemTotal/ {print int($2/1024)}' /proc/meminfo 2>/dev/null || echo 0)
  if [ "$memory_mb" -gt 0 ] && [ "$memory_mb" -lt 900 ]; then
    warn "This server has ${memory_mb} MB of memory. 1 GB or more is recommended."
  fi
  local probe=$DIR  # the nearest folder that exists: on some servers even /opt doesn't yet
  while [ ! -d "$probe" ]; do probe=$(dirname "$probe"); done
  disk_mb=$(df -Pm "$probe" 2>/dev/null | awk 'NR==2 {print $4}' || true)
  if [ -n "$disk_mb" ] && [ "$disk_mb" -lt 2048 ]; then
    warn "Only ${disk_mb} MB of disk space is free. 2 GB or more is recommended."
  fi
  # shellcheck disable=SC1091
  ok "$(. /etc/os-release 2>/dev/null && printf '%s' "${PRETTY_NAME:-Linux}"), $(uname -m), ${memory_mb} MB memory"
}

# Catch servers that can't reach the internet, or have no public IPv4 address, before
# anything else: otherwise they fail later with confusing download or certificate errors.
check_internet() {
  local problem=""
  if command -v ip >/dev/null 2>&1 && ! ip -4 route show default 2>/dev/null | grep -q .; then
    problem="This server has no public IPv4 address (it has no IPv4 route to the internet).
Inbox needs one: your domain's A record points to it, and it's how the server downloads
Docker and Inbox. In your hosting provider's dashboard, make sure the server has a public
IPv4 address (some providers offer IPv6-only or private-network-only servers). Then restart the
server and run the installer again."
  elif command -v curl >/dev/null 2>&1 && ! curl -4 -fsS --max-time 15 -o /dev/null https://get.docker.com 2>/dev/null; then
    problem="This server can't reach the internet: https://get.docker.com didn't answer.
Check its network and firewall settings in your hosting provider's dashboard (outgoing
connections must be allowed), then run the installer again."
  fi
  [ -z "$problem" ] && return
  # For install/server-test.sh, on a machine whose network allows only what the test needs.
  if [ "${INBOX_SKIP_INTERNET_CHECK:-0}" = 1 ]; then warn "(not checked) $problem"; return; fi
  if [ "$DRY_RUN" -eq 1 ]; then warn "(dry run) $problem"; return; fi
  die "$problem"
}

choose_domain() {
  step "Your Inbox address"
  if [ -z "$DOMAIN" ]; then
    if [ "$YES" -eq 1 ] || ! has_tty; then die "Give the address with --domain, e.g. --domain inbox.yourbusiness.com"; fi
    say "Inbox needs its own address, like ${bold}inbox.yourbusiness.com${reset}."
    say "In your domain's DNS settings, add an ${bold}A record${reset} for it pointing to this server's IP address."
    while :; do
      DOMAIN=$(ask "Address" | tr '[:upper:]' '[:lower:]' | sed 's|^https\{0,1\}://||; s|/.*$||')
      valid_domain "$DOMAIN" && break
      warn "That doesn't look like a domain name. Try something like inbox.yourbusiness.com"
    done
  fi
  valid_domain "$DOMAIN" || die "\"$DOMAIN\" isn't a valid domain name."
  if [ -z "$MAIL_DOMAIN" ]; then
    MAIL_DOMAIN=${DOMAIN#*.}  # inbox.acme.com.au → acme.com.au
    if [ "$YES" -eq 0 ] && has_tty; then
      MAIL_DOMAIN=$(ask "Your email domain (after the @)" "$MAIL_DOMAIN" | tr '[:upper:]' '[:lower:]' | sed 's|^@||')
    fi
  fi
  valid_domain "$MAIL_DOMAIN" || die "\"$MAIL_DOMAIN\" isn't a valid email domain."
  MAIL_HOST="mail.$MAIL_DOMAIN"
  if [ -z "$ACME_EMAIL" ] && [ "$YES" -eq 0 ] && has_tty; then
    ACME_EMAIL=$(ask "Your email, for certificate notices (optional)" "")
  fi
  ok "https://$DOMAIN, email @$MAIL_DOMAIN, mail server $MAIL_HOST"
}

install_docker() {
  step "Docker"
  if command -v docker >/dev/null 2>&1 && docker compose version >/dev/null 2>&1; then
    local version
    version=$(docker version --format '{{.Server.Version}}' 2>/dev/null) || version=""
    if [ -z "$version" ] && [ "$DRY_RUN" -eq 0 ]; then
      systemctl start docker >/dev/null 2>&1 || true
      version=$(docker version --format '{{.Server.Version}}' 2>/dev/null) || version=""
      [ -n "$version" ] || die "Docker is installed but isn't running. Try: systemctl start docker"
    fi
    ok "Docker ${version:+$version }is ready"
    return
  fi
  if [ "$DRY_RUN" -eq 1 ]; then say "${dim}(dry run: would install Docker from get.docker.com)${reset}"; return; fi
  command -v curl >/dev/null 2>&1 || { apt-get update -qq && apt-get install -y -qq curl; }
  say "Installing Docker (a minute or two)..."
  curl -fsSL https://get.docker.com | sh >/tmp/inbox-docker-install.log 2>&1 \
    || die "Installing Docker failed. Details: /tmp/inbox-docker-install.log"
  systemctl enable --now docker >/dev/null 2>&1 || true
  docker compose version >/dev/null 2>&1 || die "Docker installed, but 'docker compose' isn't available."
  ok "Docker installed"
}

public_ip() {
  curl -4 -fsS --max-time 10 https://api.ipify.org 2>/dev/null \
    || curl -4 -fsS --max-time 10 https://ifconfig.me 2>/dev/null \
    || true
}

resolved_ips() {
  getent ahostsv4 "$DOMAIN" 2>/dev/null | awk '{print $1}' | sort -u
}

check_dns() {
  step "Checking $DOMAIN points to this server"
  if [ "$SKIP_DNS" -eq 1 ] || [ "$DRY_RUN" -eq 1 ]; then say "${dim}(skipped)${reset}"; site_unchecked; return; fi
  local ip found
  ip=$(public_ip)
  [ -n "$ip" ] || { warn "Couldn't find this server's public IP address; skipping the check."; return; }
  while :; do
    found=$(resolved_ips | tr '\n' ' ')
    if printf ' %s ' "$found" | grep -q " $ip "; then
      ok "$DOMAIN → $ip"
      PUBLIC_IP=$ip
      check_mail_dns "$ip"
      check_site_dns "$ip"
      return
    fi
    warn "$DOMAIN points to: ${found:-nothing yet}. It needs to point to this server: $ip"
    say "Add (or fix) an A record for $DOMAIN with the value ${bold}$ip${reset} at your domain's DNS provider."
    say "Changes usually show up within a few minutes, sometimes longer."
    if [ "$YES" -eq 1 ] || ! has_tty; then die "The domain doesn't point here yet. Run the installer again once it does."; fi
    ask "Press Enter to check again (or Ctrl+C to stop)" "" >/dev/null
  done
}

# The mail server's name needs to point here too; MX and the rest are shown once Inbox runs
# (Settings > DNS), and can be added through Cloudflare from there.
check_mail_dns() {
  local ip=$1 found
  found=$(getent ahostsv4 "$MAIL_HOST" 2>/dev/null | awk '{print $1}' | sort -u | tr '\n' ' ')
  if printf ' %s ' "$found" | grep -q " $ip "; then
    ok "$MAIL_HOST → $ip"
  else
    warn "$MAIL_HOST doesn't point here yet (found: ${found:-nothing}). Add an A record for it: $ip"
    say "Inbox installs anyway; its Settings > DNS tab lists every mail record and checks them."
  fi
}

# When Inbox is on a subdomain of the email domain (inbox.acme.com for @acme.com), it also serves a
# simple website at acme.com (and www.), with its own certificate, until the owner puts theirs in
# its folder. Only if acme.com points here: an existing website elsewhere is left alone.
site_root() {
  case $DOMAIN in
    *."$MAIL_DOMAIN") printf '%s' "$MAIL_DOMAIN" ;;
    *) printf '' ;;
  esac
}

points_here() {
  grep -qx "$2" <<< "$(getent ahostsv4 "$1" 2>/dev/null | awk '{print $1}' | sort -u)"
}

site_unchecked() {
  local root
  root=$(site_root)
  [ -n "$root" ] || return 0
  case $WEBSITE in
    on) SITE_HOSTS="$root,www.$root" ;;
    kept) SITE_HOSTS=${PREVIOUS_SITE_HOSTS:-} ;;
  esac
  return 0
}

check_site_dns() {
  local ip=$1 root
  root=$(site_root)
  [ -n "$root" ] && [ "$WEBSITE" != off ] || return 0
  if [ "$WEBSITE" = kept ]; then SITE_HOSTS=${PREVIOUS_SITE_HOSTS:-}; ok "Website: https://$root (kept)"; return 0; fi
  if points_here "$root" "$ip" || [ "$WEBSITE" = on ]; then
    SITE_HOSTS=$root
    if points_here "www.$root" "$ip"; then SITE_HOSTS="$root,www.$root"; fi
    ok "Website: https://$root (a simple page until you add your own site)"
    points_here "www.$root" "$ip" || say "  Add an A record for www.$root too ($ip) to have www. go to it."
  else
    say "$root doesn't point here, so Inbox leaves it alone (your website stays where it is)."
    say "  For Inbox to serve a simple website there instead, point $root at $ip and run the installer again."
  fi
}

check_ports() {
  step "Mail ports"
  if [ "$DRY_RUN" -eq 1 ]; then say "${dim}(dry run: would check ports 25, 465, 587 and 993 are free)${reset}"; return; fi
  local port busy=""
  for port in 25 465 587 993; do
    if command -v ss >/dev/null 2>&1 && ss -ltnH "sport = :$port" 2>/dev/null | grep -q .; then busy="$busy $port"; fi
  done
  if [ -n "$busy" ]; then
    die "Something on this server already uses port(s)$busy (another mail server, perhaps Postfix). Stop it first: Inbox's mail server needs them."
  fi
  ok "25, 465, 587 and 993 are free"
  say "Open them in your server provider's firewall too (incoming). Some providers also block port 25"
  say "until you ask them to open it: Inbox only needs it for mail ${bold}coming in${reset}."
}

# ---------------------------------------------------------------------------
# The shared Caddy (studio-edge)

version_at_least() { printf '%s\n%s\n' "$2" "$1" | sort -V -C; }

install_edge() {
  step "The shared Caddy"
  if [ "$DRY_RUN" -eq 1 ]; then say "${dim}(dry run: would install studioapps $EDGE_VERSION and start the shared Caddy)${reset}"; return; fi
  local have=""
  if command -v studioapps >/dev/null 2>&1; then have=$(studioapps version 2>/dev/null || true); fi
  if [ -n "$have" ] && [ -z "$EDGE_SCRIPT" ] && version_at_least "$have" "$EDGE_VERSION"; then
    ok "The studioapps command is already here ($have)"
    return
  fi
  local tmp sum
  tmp=$(mktemp)
  if [ -n "$EDGE_SCRIPT" ]; then
    cp "$EDGE_SCRIPT" "$tmp"
    sum=$(sha256sum "$tmp" | cut -d' ' -f1)
    [ "$sum" = "$EDGE_SHA256" ] || warn "$EDGE_SCRIPT isn't the tested studio-edge $EDGE_VERSION (SHA-256 $sum). Using it anyway, as asked."
  else
    if ! curl -fsSL --max-time 60 "$EDGE_URL" -o "$tmp"; then
      rm -f "${tmp:?}"
      die "Couldn't download the shared Caddy's script from $EDGE_URL"
    fi
    sum=$(sha256sum "$tmp" | cut -d' ' -f1)
    if [ "$sum" != "$EDGE_SHA256" ]; then
      rm -f "${tmp:?}"
      die "The shared Caddy's script from $EDGE_URL isn't the one this installer was tested with (SHA-256 $sum, expected $EDGE_SHA256). Nothing was changed."
    fi
  fi
  install -m 0755 "$tmp" /usr/local/bin/studioapps
  rm -f "${tmp:?}"
  ok "Installed the studioapps command ($(studioapps version))"
}

ensure_edge() {
  [ "$DRY_RUN" -eq 1 ] && return 0
  if [ -n "$ACME_EMAIL" ]; then
    studioapps edge ensure --email "$ACME_EMAIL"
  else
    studioapps edge ensure
  fi
}

# ---------------------------------------------------------------------------
# Files

write_env() {
  cat > "$DIR/.env" <<EOF
# Inbox settings, read by docker compose. Edit, then run: inbox restart
INBOX_DOMAIN=$DOMAIN
INBOX_MAIL_DOMAIN=$MAIL_DOMAIN
INBOX_PUBLIC_IP=${PUBLIC_IP:-}
ACME_EMAIL=$ACME_EMAIL
INBOX_IMAGE=$IMAGE
INBOX_SITE_HOSTS=$SITE_HOSTS
INBOX_DIR=$DIR
EOF
  chmod 600 "$DIR/.env"
}

write_compose() {
  cat > "$DIR/compose.yml" <<'EOF'
# Written by the Inbox installer; re-running it replaces this file.
# Your settings are in .env; your data is in ./data.
name: inbox

services:
  app:
    image: ${INBOX_IMAGE}
    restart: unless-stopped
    environment:
      INBOX_BASE_URL: https://${INBOX_DOMAIN}
      INBOX_MAIL_HOST: mail.${INBOX_MAIL_DOMAIN}
      INBOX_PUBLIC_IP: ${INBOX_PUBLIC_IP:-}
      INBOX_ACME_EMAIL: ${ACME_EMAIL:-}
      # The website at the email domain (empty: none), and where its folder is on this server.
      INBOX_SITE_HOSTS: ${INBOX_SITE_HOSTS:-}
      INBOX_HOST_DATA_DIR: ${INBOX_DIR:-}/data
      # Requests come only through the server's shared Caddy, which is always at 172.31.250.2.
      # Forwarded client addresses (used to slow down password guessing) are trusted from it only.
      INBOX_TRUSTED_PROXIES: "172.31.250.2"
    volumes:
      - ./data:/data
    # The mail server, inside on ports above 1024 (it never runs as root).
    ports:
      - "25:2525"     # mail from other servers
      - "465:4465"    # phones sending (TLS)
      - "587:5587"    # phones sending (STARTTLS)
      - "993:9993"    # phones reading (IMAP)
    networks:
      default: {}
      studioapps:
        aliases: [inbox-app]
    logging:
      driver: local
      options:
        max-size: 10m

networks:
  # The shared Caddy's network, made by `studioapps edge ensure`.
  studioapps:
    external: true
EOF
}

# Inbox's site in the shared Caddy. The `studio` snippet adds compression, HSTS and
# an access log (inbox logs access). mail.<domain> answers too (Let's Encrypt's check for the mail
# server's own certificate, which Inbox passes to it), as do autoconfig. and autodiscover., where
# mail apps look for their settings.
write_site() {
  {
    printf '# Written by the Inbox installer (%s). Re-running it replaces this file.\n' "$DIR"
    printf '%s, %s, autoconfig.%s, autodiscover.%s%s {\n' "$DOMAIN" "$MAIL_HOST" "$MAIL_DOMAIN" "$MAIL_DOMAIN" \
      "$(printf '%s' "$SITE_HOSTS" | tr ',' '\n' | sed '/^$/d; s/^/, /' | tr -d '\n')"
    printf '\timport studio %s\n' "$SITE_NAME"
    printf '\trequest_body {\n\t\tmax_size 40MB\n\t}\n'
    if [ -n "$CADDY_EXTRA" ]; then printf '%s\n' "$CADDY_EXTRA" | sed 's/^/\t/'; fi
    printf '\treverse_proxy %s:8080\n' "$APP_HOST"
    printf '}\n'
  } > "$DIR/$SITE_NAME.caddy"
}

add_site() {
  step "Adding https://$DOMAIN to the shared Caddy"
  if [ "$DRY_RUN" -eq 1 ]; then say "${dim}(dry run: would run studioapps site add $SITE_NAME)${reset}"; return; fi
  if ! studioapps site add "$SITE_NAME" --file "$DIR/$SITE_NAME.caddy"; then
    die "The shared Caddy refused Inbox's site (see above), so nothing changed there. Fix $DIR/$SITE_NAME.caddy and run the installer again."
  fi
}

write_files() {
  step "Writing the setup to $DIR"
  mkdir -p "$DIR/data"
  write_env
  write_compose
  write_site
  if [ "$DRY_RUN" -eq 0 ]; then chown -R "$APP_UID:$APP_UID" "$DIR/data"; fi
  ok "compose.yml, $SITE_NAME.caddy and .env"
}

install_command() {
  local bin=/usr/local/bin/inbox cron=/etc/cron.daily/inbox-backup
  if [ "$DRY_RUN" -eq 1 ]; then bin="$DIR/inbox"; cron="$DIR/inbox-backup.cron"; fi
  write_ctl > "$bin"
  chmod 755 "$bin"
  printf '#!/bin/sh\n# Daily Inbox backup (databases and mail), keeping two weeks.\n%s backup --keep 14 --quiet\n' "$bin" > "$cron"
  chmod 755 "$cron"
  ok "Added the 'inbox' command and a daily backup"
}

# The data on an encrypted volume (studio-edge's `studioapps encrypt`, design §8.1): on a new
# server straight away, before anything runs; on one with data already, only when the owner says
# (`inbox encrypt`), because it stops every app for a few minutes.
encrypt_data() {
  step "Encrypted data"
  if [ "$DRY_RUN" -eq 1 ]; then say "${dim}(dry run: would put /opt/studioapps on an encrypted volume)${reset}"; return; fi
  if [ "$NO_ENCRYPT" -eq 1 ]; then say "Left unencrypted, as asked (--no-encrypt). Encrypt it later with: inbox encrypt"; return; fi
  if studioapps encrypt status 2>/dev/null | grep -q "Encrypted:"; then ok "Every app's data is on the encrypted volume"; return; fi
  case "$DIR" in
    /opt/studioapps/*) ;;
    *) warn "Inbox's folder ($DIR) isn't under /opt/studioapps, so the encrypted volume wouldn't hold it. Left as it is."; return ;;
  esac
  if [ -n "$(find /opt/studioapps -mindepth 1 -maxdepth 2 -not -path '/opt/studioapps/edge*' -print -quit 2>/dev/null)" ]; then
    warn "This server already has Studio app data, which isn't encrypted on disk. When a few minutes' break suits, run: inbox encrypt"
    return
  fi
  if studioapps encrypt setup --yes; then
    ok "Every app's data on this server will be on an encrypted volume"
  else
    warn "Couldn't set up the encrypted volume (see above). Inbox works without it; try later with: inbox encrypt"
  fi
}

# The `inbox` command installed on the server.
write_ctl() {
  printf '#!/usr/bin/env bash\nINBOX_DIR=%q\nEDGE_DIR=%q\nSITE_NAME=%q\n' "$DIR" "$EDGE_DIR" "$SITE_NAME"
  cat <<'EOF'
# Manage Inbox. Installed by the Inbox installer.
set -euo pipefail
cd "$INBOX_DIR"
compose() { docker compose --project-directory "$INBOX_DIR" "$@"; }
domain() { sed -n 's/^INBOX_DOMAIN=//p' .env; }

usage() {
  cat <<USAGE
Usage: inbox COMMAND

  status                     Is it running? Shows the address, the mail server, and what the
                             shared Caddy serves.
  logs [app|mail|caddy|access]
                             Follow Inbox's log, the mail server's, the shared Caddy's, or
                             Inbox's access log (Ctrl+C to stop).
  update                     Get the latest version and restart. Everything is backed up first.
  backup [--keep N]          Back up the databases and all mail to $INBOX_DIR/backups, encrypted.
                             The mail server stops for the few seconds the copy takes.
  restore FILE [--key KEY]   Replace everything with a backup (asks first). A backup from another
                             server needs the recovery key from Settings > Backups: --key FILE.
  encrypt [status|finish|undo]
                             Put every Studio app's data on an encrypted volume (stops them for a
                             few minutes), then delete the old copy once all's well (finish).
  restart | stop | start
  reset-password EMAIL       Set a new password for someone who's locked out.
  uninstall                  Stop Inbox and take its site off the shared Caddy.
                             The data and backups are kept in $INBOX_DIR.
  version

The shared Caddy, which other Studio apps on this server also use, has its own command:
studioapps (try: studioapps sites).
USAGE
}

backup() {
  local keep=0 quiet=0
  while [ $# -gt 0 ]; do
    case $1 in --keep) keep=$2; shift 2 ;; --quiet) quiet=1; shift ;; *) shift ;; esac
  done
  local args=(backup --keep "$keep")
  [ "$quiet" -eq 1 ] && args+=(--quiet)
  compose exec -T app inbox "${args[@]}"
  # The backup is written inside the data folder; keep it beside the others, readable by root only.
  find data/backups -maxdepth 1 -name 'inbox-*.tar.gz*' -exec chmod 600 {} + 2>/dev/null || true
}

uninstall() {
  local answer
  printf 'This stops Inbox and its mail server, and takes https://%s off the shared Caddy.\n' "$(domain)"
  printf 'Mail sent to your addresses will be refused until Inbox runs again.\n'
  printf 'Your data and backups stay in %s. Type "uninstall" to continue: ' "$INBOX_DIR"
  read -r answer
  [ "$answer" = "uninstall" ] || { echo "Cancelled."; exit 1; }
  backup || true
  studioapps site remove "$SITE_NAME" || true
  compose down
  rm -f /usr/local/bin/inbox /etc/cron.daily/inbox-backup
  echo "Inbox is uninstalled. Its data and backups are still in $INBOX_DIR;"
  echo "delete that folder too if you no longer need them."
}

restore() {
  local file=${1:-} answer name key="" key_arg=()
  [ "${2:-}" = "--key" ] && key=${3:-}
  [ -f "$file" ] || { echo "Usage: inbox restore data/backups/inbox-....tar.gz.age [--key recovery-key.txt]" >&2; exit 1; }
  [ -z "$key" ] || [ -f "$key" ] || { echo "No key file at $key" >&2; exit 1; }
  printf 'This replaces ALL current Inbox data and mail with %s. A backup of the current data is made first.\nType "restore" to continue: ' "$file"
  read -r answer
  [ "$answer" = "restore" ] || { echo "Cancelled."; exit 1; }
  backup
  name=$(basename "$file")
  case $(realpath "$file") in
    "$(realpath data)"/*) ;;
    *) cp "$file" "data/backups/$name" ;;
  esac
  if [ -n "$key" ]; then
    install -m 600 "$key" data/backups/.restore-key
    key_arg=(--key /data/backups/.restore-key)
  fi
  compose stop app
  compose run --rm --no-deps -T app inbox restore "/data/backups/$name" "${key_arg[@]}" || { rm -f data/backups/.restore-key; compose start app; exit 1; }
  rm -f data/backups/.restore-key
  compose start app
  echo "Restored. Open https://$(domain)"
}

case ${1:-help} in
  status)
    compose ps
    printf '\nAddress: https://%s\n' "$(domain)"
    curl -fsS --max-time 5 "https://$(domain)/api/v1/health" && echo || echo "Not answering at https://$(domain) yet."
    printf '\nThe shared Caddy:\n'
    studioapps sites || true
    ;;
  logs)
    case ${2:-app} in
      caddy) docker logs -f --tail 200 studioapps-edge ;;
      access) tail -n 200 -f "$EDGE_DIR/data/logs/$SITE_NAME.log" ;;
      mail) compose exec -T app inbox mail-log --lines 300 ;;
      *) compose logs -f --tail 200 app ;;
    esac
    ;;
  update)
    backup
    compose pull --ignore-pull-failures
    compose up -d --remove-orphans
    docker image prune -f >/dev/null
    echo "Updated. The databases and the mail server's settings are brought up to date on start."
    ;;
  backup) shift; backup "$@" ;;
  restore) shift; restore "$@" ;;
  restart) compose restart ;;
  stop) compose stop ;;
  start) compose up -d ;;
  reset-password) compose exec -T app inbox reset-password --email "${2:?Usage: inbox reset-password EMAIL}" ;;
  uninstall) uninstall ;;
  encrypt)
    case ${2:-setup} in
      setup) studioapps encrypt setup ;;
      status|finish|undo|grow) shift; studioapps encrypt "$@" ;;
      *) usage; exit 1 ;;
    esac ;;
  version) compose exec -T app python -c "import studioapps.inbox as i; print(i.__version__)" ;;
  help|--help|-h) usage ;;
  *) usage; exit 1 ;;
esac
EOF
}

# ---------------------------------------------------------------------------

start() {
  step "Starting Inbox"
  if [ "$DRY_RUN" -eq 1 ]; then say "${dim}(dry run: would run docker compose pull and up)${reset}"; return; fi
  (cd "$DIR" && docker compose pull --quiet --ignore-pull-failures && docker compose up -d --remove-orphans) \
    || die "Starting failed. See: cd $DIR && docker compose logs"
  ok "Inbox is running"
}

wait_for_https() {
  [ "$DRY_RUN" -eq 1 ] && return
  say "Waiting for the HTTPS certificate (usually under a minute)..."
  local i tries=${INBOX_HTTPS_WAIT:-60}  # install/server-test.sh checks for itself
  for i in $(seq 1 "$tries"); do
    if curl -fsS --max-time 5 "https://$DOMAIN/api/v1/health" >/dev/null 2>&1; then
      ok "Running at https://$DOMAIN"
      return
    fi
    sleep 3
    [ $((i % 10)) -eq 0 ] && say "${dim}still waiting...${reset}"
  done
  warn "Inbox started, but https://$DOMAIN isn't answering yet."
  say "Check the domain's A record, and that ports 80 and 443 are open in your provider's firewall."
  say "Then see what the shared Caddy says: inbox logs caddy"
}

finish() {
  printf '\n%sInbox is installed.%s\n\n' "$bold" "$reset"
  if [ "$EXISTING" -eq 1 ]; then
    say "  Open ${bold}https://$DOMAIN${reset} and log in as usual."
  else
    say "  Open ${bold}https://$DOMAIN${reset} to create your account. Do it now:"
    say "  the first person to open it becomes the owner."
  fi
  say ""
  say "  Then, in Settings: your email domain is ${bold}$MAIL_DOMAIN${reset}; add your sending"
  say "  provider's SMTP details (Sending), and the DNS records listed under DNS."
  say ""
  say "  Useful commands:  inbox status | logs | logs mail | update | backup"
  say "  Your data:        $DIR/data   (mail and settings; backed up daily to $DIR/data/backups)"
  if [ -n "$SITE_HOSTS" ]; then
    say "  Your website:     https://${SITE_HOSTS%%,*}   (put your own site's files in $DIR/data/website)"
  fi
  say "  The shared Caddy: studioapps sites   (other Studio apps can now join this server)"
  say ""
}

main() {
  parse_args "$@"
  load_existing
  printf '%sInbox installer%s\n' "$bold" "$reset"
  check_system
  check_internet
  choose_domain
  install_docker
  check_dns
  check_ports
  install_edge
  encrypt_data
  ensure_edge || die "The shared Caddy didn't start (see above)."
  write_files
  install_command
  start
  add_site
  wait_for_https
  finish
}

main "$@"
