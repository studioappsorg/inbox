# What StudioHub needs for Inbox

Inbox runs behind StudioHub like the other apps (manifest, signed calls, people, settings). Its
mail server, though, has to be reachable from the internet on the mail ports and under
`mail.<domain>`, which no other Studio app needs. As of StudioHub 0.9.8 the hub can't do these
three things yet. Inbox is ready for each; the hub's side is small.

## 1. Publish Inbox's mail ports

The runner (`runner.py`, `_create_app`) creates every app container with no published ports;
the shared Caddy reaches them over the `studioapps` network. Inbox's mail server listens inside
its container on ports above 1024 and needs them published on the server:

| Server port | Container port | For |
| --- | --- | --- |
| 25 | 2525 | mail from other servers |
| 465 | 4465 | phones sending (TLS) |
| 587 | 5587 | phones sending (STARTTLS) |
| 993 | 9993 | phones reading (IMAP) |

Suggested change: a `publish` list in the catalog entry, which `catalog_entry_problem` checks
(only ports from an allowed list, one app per server port) and `_create_app` passes to Docker's
`HostConfig.PortBindings`:

```json
{
  "slug": "inbox",
  "name": "Inbox",
  "image": "ghcr.io/studioappsorg/inbox@sha256:…",
  "port": 8080,
  "env": { "INBOX_BASE_URL": "{public_url}/{slug}" },
  "publish": [[25, 2525], [465, 4465], [587, 5587], [993, 9993]]
}
```

Inbox works out the mail server's name from its address (`studio.acme.com/inbox` →
`mail.acme.com`; hosted, `{account}.getstudioapps.com` → `mail.getstudioapps.com`), so no other
setting is needed; `INBOX_MAIL_HOST` overrides it.

An update starts the new container beside the old one, so ports can't be held by both: for an
app with `publish`, the runner stops the old container before starting the new one (a few
seconds without mail; senders retry). The manifest also lists the ports (`mail_ports`), so the
hub can check the image and the catalog agree.

## 2. Route mail.<domain>, autoconfig.<domain> and autodiscover.<domain> to Inbox

Let's Encrypt checks the mail server's certificate request at
`http://mail.<domain>/.well-known/acme-challenge/…`, and mail apps look for their settings at
`autoconfig.<domain>` and `autodiscover.<domain>`. Inbox answers all three (`public.py`); the
hub's Caddy site file (`gateway.py`) needs these host names sent to Inbox's container, outside
the gateway's sign-in, as the standalone installer does:

```
mail.example.com, autoconfig.example.com, autodiscover.example.com {
	reverse_proxy inbox-app:8080
}
```

On a hosted hub, one mail server serves every account: `mail.getstudioapps.com` (one host, one
certificate), and each customer's MX points at it. Their autoconfig hosts stay per customer.

## 3. Send Inbox the account's sending password

Inbox's mail server sends every message through the account's sending provider (it never sends
straight to other servers). It declares `uses_settings: ["profile", "sending"]` and accepts
`PUT /_studio/accounts/{a}/settings`; with an SMTP `sending` section it sets the account's relay
and shows it locked ("set in StudioHub"). The hub sends sending's secrets only to the apps in
`SENDING_SECRET_APPS` (`business.py`), today just Campaign, so add `inbox` there.

Until then, owners can enter the SMTP details in Inbox's own Settings > Sending (every app must
also run standalone, so this stays available).

## 4. Send Inbox the business's email domain

Inbox's primary domain under StudioHub is the hub's (Domains-Design.md §4), and every Studio app
uses only that one. Add a **Domain** field to the hub's Business settings (`profile.domain` in
studioapps-common's `Profile` section) and include it in what the hub sends
(`PUT /_studio/accounts/{a}/settings`). Inbox then makes it the primary and locks it.

Until the field exists, Inbox uses the domain of `sending.from_email`, when there is one.

Other domains are Inbox's own, added in its Settings › Domains; the hub needn't know about them.

## Also

- Add Inbox to `studio-checks` (`addresses.json`): `getstudioapps.com/inbox`,
  `ghcr.io/studioappsorg/inbox`, `studioappsorg/inbox`. Inbox's CI doesn't run that check yet
  because the list doesn't have it.
- `catalog/catalog.json`: the entry above, once the first image is released.
