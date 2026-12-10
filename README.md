# Inbox

Email for everyone in a small business, on your own server: a mailbox at your domain for each
person, shared mailboxes like info@, phones that set themselves up, and a simple web client.

Part of [Studio Apps](https://getstudioapps.com): open-source apps that do everything you need
and nothing you don't. MIT licensed. The mail server inside is
[Stalwart](https://stalw.art), unmodified (AGPL-3.0).

- **A mailbox for each person**, made as they're added: `firstname@yourdomain` (or
  `firstname.lastinitial@` when that's taken), 5 GB each. Renaming keeps the old address.
- **Shared mailboxes** (info@, accounts@) that chosen people read and send as. Aliases.
- **Web mail**: folders, a page at a time, messages in a pop-up, reply, forward, drafts,
  attachments, stars, junk, search, live updates. HTML is cleaned and pictures from other
  sites are held back until you say.
- **Phones**: an app password each, set up by scanning a QR code (iPhone profile included).
- **Your rules, signature and out-of-office**, working as mail arrives, phones too.
- **Leavers**: phones stop at once, mail forwarded for 90 days, a reminder, then deleted;
  export a copy first.
- **Sending only through your provider** (Postmark, Mailgun, SMTP2GO, AuthSMTP, SES…), so mail
  arrives and isn't spam. Inbox never sends straight to other servers.
- **DNS** records listed and checked, or added through Cloudflare; the mail server's
  certificate from Let's Encrypt.

The [design](docs/Inbox-design.md) explains how it all works; what StudioHub needs to run it is
in [StudioHub-changes](docs/StudioHub-changes.md).

## Install

On a fresh Ubuntu or Debian server with `inbox.yourdomain` and `mail.yourdomain` pointing at it:

```sh
curl -fsSL https://getstudioapps.com/inbox | sudo bash
```

See [install/README.md](install/README.md) for what it does and what to set up afterwards.

## Behind StudioHub

Set `STUDIO_HUB=on` (StudioHub does) and Inbox serves `/inbox`, takes people and roles (Owner,
User) from the hub, keeps each account's database in `<data>/<account>/inbox/`, gives everyone
the hub adds a mailbox at the account's domain, switches it off when the hub takes Inbox away,
and takes sending from the hub's Business settings. One mail server serves every account's
domain. The hub's own calls arrive at `/_studio/…`, signed.

## Develop

Press **F5** in VS Code ("Inbox"). The first time it makes `.venv`, installs the web app's
packages and downloads the mail server (Stalwart, checked against its checksum) into
`stalwart-bin/`; then it runs everything on http://localhost:8130.

By hand:

```sh
python3 scripts/dev_setup.py
INBOX_DATA_DIR=./data INBOX_STALWART_BIN=./stalwart-bin/stalwart INBOX_SPAM_NETWORK_CHECKS=0 \
  .venv/bin/inbox serve --port 8130
cd web && npm run dev     # rebuilds the web app as you save
```

On your computer, mail for your test domain can be delivered to port 2525
(`swaks --server localhost:2525 --to you@yourtestdomain …`); set Sending to any SMTP server
(Mailpit: `docker compose up mailpit`, server `localhost`, port 1025, security None).

Checks, as on GitHub:

```sh
cd server && ruff check . && ruff format --check . && mypy \
  && INBOX_TEST_STALWART_BIN=../stalwart-bin/stalwart pytest -q
cd web && npm run typecheck && npm run build
```

The tests start a real Stalwart (from `INBOX_TEST_STALWART_BIN`) and an SMTP server standing in
for the sending provider, then make mailboxes, deliver, send, forward and export for real.
Without the binary those tests are skipped.

## Release

Set the version in `server/pyproject.toml`, `server/studioapps/inbox/__init__.py` and
`web/package.json`, add it to `CHANGELOG.md`, merge, then **Actions → Release → Run workflow**
on `main` with the version. It runs the checks, builds the image for Intel/AMD and ARM (with
Stalwart inside) and pushes it to `ghcr.io/studioappsorg/inbox`, and publishes the installer.

Copyright (c) 2026 Gavin Melhuish.
