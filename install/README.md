# Installing Inbox

On a fresh Ubuntu or Debian server, with a domain for Inbox (e.g. `inbox.yourbakery.com.au`)
and for its mail server (`mail.yourbakery.com.au`) both pointing at it:

```sh
curl -fsSL https://getstudioapps.com/inbox | sudo bash
```

It asks for Inbox's address and your email domain (what comes after the @), then:

1. installs Docker if it isn't there;
2. checks the addresses point at this server, and that the mail ports (25, 465, 587, 993) are free;
3. sets up the server's shared Caddy (the `studioapps` command from
   [studio-edge](https://github.com/studioappsorg/studio-edge)), which holds ports 80 and 443 for
   every Studio app on the server;
4. runs Inbox (and its mail server, inside the same container) behind it;
5. adds the `inbox` command and a daily backup;
6. when Inbox is on a subdomain of your email domain (`inbox.yourbakery.com.au`) and the domain
   itself points at this server, serves a simple website there (`yourbakery.com.au`, and `www.`),
   with its own certificate. Replace it with your own site by putting its files in
   `/opt/studioapps/inbox/data/website`.

Running it again is safe: it keeps your data and settings.

## After installing

1. Open the address it prints and create your account (the first person is the owner).
2. **Settings > Domain**: type your email domain. Your mailbox is made straight away.
3. **Settings > Sending**: your sending provider's SMTP server, username and password. All mail
   leaves through it; Inbox never sends straight to other servers. Add the provider's SPF and
   DKIM records to your DNS as it asks.
4. **Settings > DNS**: add the records listed (MX, the mail server's A record, autoconfig), or
   paste a Cloudflare token and press *Add them through Cloudflare*. Press *Check again* until
   each has a tick.
5. **Settings > Server**: press *Get certificate*, so phones trust the mail server.
6. Open the mail ports in your server provider's firewall. Some providers block port 25 until
   you ask; Inbox needs it only for mail coming **in**.

## Options

| Option | Meaning |
| --- | --- |
| `--domain inbox.example.com` | Inbox's address |
| `--mail-domain example.com` | Your email domain; the mail server is `mail.<it>` |
| `--email you@example.com` | For Let's Encrypt's certificate notices |
| `--dir DIR` | Where it's installed (default `/opt/studioapps/inbox`) |
| `--image IMAGE` | The Inbox image to run |
| `--yes` | Ask nothing (needs `--domain`) |
| `--skip-dns-check` | Don't check the domain points here |
| `--no-website` | Don't serve a website at the email domain |
| `--website` | Serve it even if the check can't see the domain point here |
| `--dry-run` | Write the files, install and start nothing |

## The `inbox` command

`inbox status | logs [app|mail|caddy|access] | update | backup [--keep N] | restore FILE |
restart | stop | start | reset-password EMAIL | uninstall | version`

Backups hold the databases, every mailbox and the key that opens the mailbox credentials, in
one `.tar.gz` under `data/backups`. The mail server stops for the few seconds the copy takes
(its store can't be copied while it runs); mail arriving meanwhile is retried by the sender.
