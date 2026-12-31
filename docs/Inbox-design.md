# Studio Apps Inbox — Design Doc (v1)

*App name: **Inbox**. Status: built as v0.1.0 (10 Dec 2026). Changes made while building are marked **Built:**.*

## 1. Summary

Inbox is a Studio app that gives every person in a business a mailbox at the business's own domain, plus a simple web mail client. It runs inside StudioHub like the other apps and can also run standalone.

Mailboxes live in **Stalwart**, an open-source mail server running unmodified beside the Inbox server, in the same container (**Built:** StudioHub runs one container per app, so the image bundles the Stalwart binary; see §3). Inbox is the friendly front end. It handles mailbox creation, the client UI and settings. Stalwart stores and receives the mail.

**Inbox does not send directly to the internet.** Outgoing mail goes from Stalwart to the site's existing sending provider, the same one already set up once in StudioHub.

## 2. Goals and non-goals

**Goals**

- One mailbox per person, created automatically when the Owner adds them.
- A clean, non-technical web client that follows the Studio Apps design rules.
- A one-step install: container, domain, DNS, relay.
- A setup that ordinary small businesses can keep running without maintenance.

**Non-goals for v1**

- Sending directly to recipients' servers (no IP reputation, PTR or outbound port 25 work).
- End-to-end or Proton-style encryption (possible v2).
- Calendar and contacts. Stalwart supports CalDAV and CardDAV, but Contact owns contacts and Timekeeper owns bookings.
- Changing Stalwart's code. It is AGPL and runs unmodified as a separate service.

## 3. Architecture

```
 Browser ──> Inbox app (Preact UI + Python API, SQLite)
                │  JMAP (mail data)          │  JMAP management (urn:stalwart:jmap)
                ▼                            ▼
            Stalwart (same container)  <──── StudioHub (people added/removed)
                │  inbound :25 (MX)          
                │  outbound relay ──> sending provider (smarthost)
                ▼
            /data/<account>/inbox/stalwart   (mail store, backed up)
```

- **Inbox app:** `studioapps.inbox`, using the shared kit. It has its own SQLite database for settings, per-user preferences and encrypted mailbox credentials.
- **Stalwart:** **Built:** the unmodified 1.3.2 release binary (0.16.27 until Inbox 0.15), bundled in Inbox's image (checksum-verified; licence and source address in `/usr/share/doc/stalwart`). Installs from before 0.15 have their data moved to 1.x's layout on the first start, by Stalwart's own `stalwart-migrate` (also bundled, unmodified): `studioapps/inbox/stalwart/upgrade.py`, rehearsed in CI by `scripts/rehearse_upgrade.py`. `.store-version` in the mail server's folder says which layout `data` holds; the 0.16 data is kept as `data-0.16`. Inbox starts it, restarts it if it stops, and stops it for backups. Before its first real start it runs in Stalwart's recovery mode so Inbox can set its listeners: inside the container every port is above 1024 (smtp 2525, submission 5587, submissions 4465, imaps 9993; its own API on 127.0.0.1:8085), published as 25, 587, 465 and 993. Stalwart's rules that tell other servers' mail from phones' by "port 25" are pointed at 2525. Certificate for `mail.<domain>`: Stalwart's own ACME (HTTP-01; Caddy passes `mail.<domain>/.well-known/acme-challenge/` to Inbox, which passes it to Stalwart).
- **Management:** all through Stalwart's JMAP management API (`x:Account/set`, `x:Domain/set` and so on). The old `/api/...` REST endpoints were removed in 0.16, so don't use them. Field names follow 1.x (e.g. `implicitTls`, `maxRequestSize`, FileNode `@type`/`mediaType`); Stalwart's `SCHEMA_CHANGES.md` in stalwart-migrate lists what changed from 0.16.
- **Mail data access:** the app's API talks JMAP to Stalwart for each user (Mailbox/get, Email/query, Email/get, Email/set, EmailSubmission/set). The browser never talks to Stalwart directly.

## 4. Install flow

Run by the StudioHub app catalog or the standalone installer:

1. Start Stalwart (bundled), with its data at `<data>/stalwart` (one mail server for the install; behind StudioHub, for every account).
2. Generate an admin credential and store it encrypted in Inbox's settings (never shown to users).
3. Create the business domain in Stalwart.
4. **Set the outbound relay:** route all remote delivery to the hub's outbound mail server (host, port, user, password). There's a single source of truth, and Stalwart follows the hub's settings when they change.
5. **DNS through the Cloudflare API:**
   - `MX` → `mail.<domain>`
   - `A` (and `AAAA` if there's an IPv6 address) for `mail.<domain>`
   - Autoconfig/autodiscover and SRV records (`_imaps._tcp`, `_submission._tcp`) so phone and desktop apps set themselves up
   - SPF and DKIM stay as the **provider** requires, because the provider sends
6. Open inbound 25, 993, 587 and 465 in the firewall.
7. Run a self-test: send a test message through the provider to a new mailbox and confirm it arrives. Show green ticks in the How To panel.

Steps that can't be automated (for example DNS not on Cloudflare) show the exact records to add, with a "Check again" button.

## 5. Account lifecycle

| Event (StudioHub or standalone Owner) | Inbox does |
|---|---|
| Person added with Inbox access | Creates a Stalwart account `firstname@domain` (editable), sets a quota and random credentials stored encrypted |
| Name or email changed | Updates the account and adds the old address as an alias |
| Inbox access removed or person suspended | Disables login and keeps mail |
| Person deleted | The Owner picks who receives forwarded mail (default: the Owner). New mail forwards there for **90 days**, then the mailbox is deleted. Before deleting, the Owner can download an export (.mbox zip). A reminder appears 7 days before deletion, and the Owner can extend it or delete early |
| Password reset | Not needed for web use. Phone and desktop apps use **app passwords**, which the user creates or revokes; the Owner can revoke them all for a person |

**Address format (decided 10 Dec 2026):** the default is `firstname@domain`, lowercase. Accents are stripped and spaces and punctuation removed (Mary-Jane → `maryjane@`). The Owner sees the suggested address in the Add Person popup and can change it before saving. If the name is already taken by another person, a shared mailbox or an alias, the suggestion becomes `firstname.lastinitial@` (then `firstname.lastname@`), and the clash is shown in the popup.

- **Shared mailboxes** (info@, accounts@) are Stalwart group accounts. The Owner picks who can see them.
- **Aliases** are managed in Inbox settings (Owner only).
- **Quota (decided 10 Dec 2026):** **5 GB** per mailbox by default. The Owner can change the default and any single mailbox. A usage bar shows in settings, with warnings at 80% and 95% (in-app and by email). Shared mailboxes get their own 5 GB.

**On its own, as behind StudioHub (0.37.0):** what StudioHub does for Inbox behind it, Inbox does for itself when installed alone (`signin.py`, `branding.py`):

- **Invitations:** Owner > People > Add a person emails an invitation to an address outside Inbox. The person chooses their own password from the link (7 days, once) and signs in with their new mailbox address; the outside address is kept as their recovery address. With no sending set up, the Owner gets the link to pass on. A starting password set by the Owner is still an option.
- **Forgotten passwords:** the sign-in screen emails a link (an hour, once) to the person's recovery address, or their sign-in email when that isn't a mailbox here. It answers the same whether or not the person exists. Using it signs them out everywhere else.
- **Two-step sign-in:** My settings > Sign-in: an authenticator app, passkeys (which can also sign in on their own) and ten recovery codes, with `studioapps.auth` as StudioHub uses. The authenticator's secret is sealed with Inbox's own key. An Owner can turn off someone's two-step sign-in (Owner > People), and `inbox reset-two-step --email …` does it on the server.
- **Business:** Owner > Business (Settings > Business behind StudioHub) sets the logo, accent colour, footer and business address of Inbox's emails, in the same shared settings sections StudioHub's Business settings fill. The logo is kept in the database (so backups have it) and served at `/p/logo/<name>`. Buttons get dark words on light accents.
- **The Owner area (0.39.0), set out as AstrologyStudio's.** On its own install the top bar has **Owner** (behind StudioHub it stays **Settings**, beside the hub's). Its sections, one tab each: People, Activity, then Inbox's own: Mailboxes, Domains, DNS, Email (the sending provider's SMTP server, and a test sent to any address), Email designs, Business (logo, accent, footer, address, Terms and Privacy links, the website), Files, Server and Backups. Older /settings/… addresses go to the same place.
- **Email designs (0.39.0), as in AstrologyStudio** (email_design.py). Every email Inbox writes is a template the owner can change: the invitation, the password reset, the My Vault export link, a mailbox nearly full, and a leaver's mailbox about to be deleted. Each is a subject and a body in a small markup (blank line: paragraph; `**bold**`, `*italic*`, `[text](https://…)`, `[[Button|{link}]]` on its own line) with `{placeholders}`; values are escaped and markup in them does nothing; a template that misses a required placeholder (`{link}`) or uses an unknown one isn't saved. Clicking an email opens it in a window with a live preview in light, dark and plain text, **Send me a test** (put in the owner's own Inbox, so it works before sending is set up), and **Reset to default**. No row in `email_templates` means the built-in wording, so upgrades can improve it. The look every email shares: the sender's name (the business's, or one set here, shown as `{site}`), a reply-to address, and from Business the logo, accent colour and footer.

Behind StudioHub all of these are the hub's, and Inbox's own are hidden.

**Authentication:** people sign in to StudioHub (or Inbox standalone) as usual. The Inbox API uses the stored per-user credential to talk to Stalwart, so users never see a mailbox password. A later option is Stalwart trusting the hub's identity provider (OIDC or SCIM) instead of stored credentials.

## 6. Client — v1 features

Follows the Studio Apps rules: a web app, not a web site; no page scrolling on desktop; long lists paged in one window; items open in a popup modal; buttons on the side set in Appearance; light and dark modes with an accent colour; the numbered How To side panel.

- Side bar: Inbox, Sent, Drafts, Archive, Junk, Trash, custom folders (**Built:** folders inside folders, shown as a tree), labels, shared mailboxes
- Message list: paged, with unread state, flags, multi-select, move, archive and delete
- Message view (popup): sanitised HTML (remote images blocked until allowed), attachments, reply, reply-all, forward
- Compose (popup): rich text, attachments, signature per identity, send-from shared mailbox, draft autosave
- Search: from, to, subject, body, date range, has-attachment and label (JMAP Email/query)
- Labels (**Built:** 0.3.0): a mailbox's labels, each with a name and colour, are in Inbox's database (`labels`); a message has one when it carries the label's keyword (`lbl_…`, the label's id in lower case) in Stalwart. So labels go with a message between folders, are shared in a shared mailbox, are searched with `hasKeyword`, and show on phones as IMAP flags. Renaming changes only the database; deleting takes the keyword off every message first.
- Junk: "Not junk" and "Junk" buttons that train Stalwart's filter
- Settings (per user): signature, out-of-office (Sieve vacation), simple rules (Sieve), app passwords
- Forwarding (0.45.0): all mail, or a rule's, sent on by the same Sieve script (rules.py, sieve.py). Outside the business it is rewritten From the mailbox with Reply-To the writer, because sending providers only take the business's own domains
- Removed addresses (0.45.0): owners free an address kept after someone has gone, or for an invitation (removed.py)
- My Vault (0.46.0): everything in an item but its name and kind is locked in the browser; the server refuses anything else (vault.py, web/src/vault)
- Notifications (0.47.0): new mail and calendar reminders by Web Push, sent by Inbox itself, on its own only ([Notifications-Design.md](Notifications-Design.md))
- Settings (Owner): domain status and DNS checks, quotas, aliases, shared mailboxes, retention
- Live updates: JMAP push (WebSocket or EventSource) so new mail appears without refreshing

**Integrations (later, through hub hooks):** an "Add to Contact" button on a sender, linking a thread to a Contact record, and "Create booking" from an email.

## 6a. Phone and desktop apps (decided 10 Dec 2026: in v1)

Phones and desktop mail apps (Apple Mail, Gmail app, Outlook, Thunderbird) connect directly to Stalwart:

- **Reading:** IMAP on 993 (TLS).
- **Sending:** submission on 587 (STARTTLS) or 465 (TLS). Stalwart passes the mail to the provider through the same relay as web mail, so phone sending needs no extra setup.
- **Sign-in:** never the StudioHub password. Each device gets its own **app password**, made in Inbox → Settings → Phones & apps. Each one is labelled (for example "Gavin's iPhone"), shows when it was added (**Built:** Stalwart doesn't report when an app password was last used), and can be revoked on its own. Removing a person's Inbox access revokes all of theirs.
- **Set up on phone popup** (a numbered How To panel):
  1. Choose the device type.
  2. Inbox creates the app password and shows it once.
  3. iPhone/Mac: download a configuration profile (.mobileconfig) that fills in everything. Android/other: a QR code and the server settings (`mail.<domain>`, ports and username) with copy buttons.
- **Autoconfig** DNS records let most apps fill in the server settings from just the email address.
- Folders, read state and flags stay in sync between the web client and devices, because they all use the same mailbox.

## 7. Security and operations

- Stalwart's web admin is not public. Only the Inbox app holds admin credentials, and they're encrypted at rest.
- HTML mail is sanitised server-side, and remote content is proxied or blocked.
- Rate limits on login, plus Stalwart's built-in fail2ban-style blocking for IMAP and SMTP. These matter more now that 993 and 587 are public.
- IMAP and submission accept app passwords only, so a leaked StudioHub password can't be used to read mail from a device.
- **Backups:** Stalwart (RocksDB) has no live backup, so copying the folder while it runs isn't safe. Nightly: stop Stalwart, copy `<data>/stalwart/data`, start it again (**Built:** `inbox backup`; the running server does the stop and copy, and includes the databases and the credentials key). This takes seconds to a few minutes, and senders automatically retry any mail that arrives meanwhile, so nothing is lost. On large or hosted stores, use a disk snapshot instead (Vultr snapshot or LVM/btrfs). Restoring is tested in iteration 1.
- **Updates:** the hub's self-update pins Stalwart to a tested tag. No `latest`, and no unattended major upgrades.
- **Health:** the hub's app health page shows whether the mail server is answering, its restarts and queue size.

## 8. Resource footprint

- Image about 60 MB compressed (the official amd64 image).
- RAM roughly 100–500 MB idle, depending on configuration and filters. 1 GB is fine for a small team. Allow 2 GB on a VPS that also runs the other Studio apps.
- Disk: the mail store, about 1–5 GB per active user over time. Size quotas to fit.

## 9. Hosted plan notes

- **Decided:** one shared Stalwart serving many domains (one per customer account), consistent with "one install serving all companies".
- The per-account data folder rule still holds for app settings. Stalwart's own store is shared, so check whether per-account export and deletion are clean enough.
- Mailbox storage becomes a real cost. Consider a storage allowance in the A$19.95 plan with paid extra storage.

## 10. Decisions (all settled 10 Dec 2026)

1. ~~App name~~ — decided: **Inbox** (10 Dec 2026).
2. ~~Mailbox address format~~ — decided: **`firstname@`** by default, editable by the Owner, with clash fallback (see section 5).
3. ~~Phone/desktop apps~~ — decided: **yes, in v1** (IMAP + submission, see section 6a).
4. ~~Default quota and retention~~ — decided: **5 GB**; a deleted person's mail forwards to a chosen person for **90 days**, then the mailbox is deleted, with an export option (see section 5).
5. ~~Store backend~~ — decided: **RocksDB**, Stalwart's native store and its recommended choice for a single server. Inbox's own settings stay in SQLite as in every other app. Backups: see section 7.
6. ~~Hosted layout~~ — decided: **one shared Stalwart** serving all customer domains. Iteration 1 must prove a single customer's mail can be cleanly exported and deleted on its own.

## 11. Iteration plan

| Iteration | Scope | Rough effort |
|---|---|---|
| 1 | Installer: container (RocksDB store), domain, relay, DNS, self-test; Owner settings page with DNS checks; backup/restore test; per-customer export/delete test for hosted | 4–5 days |
| 2 | Account lifecycle hooks from StudioHub and standalone; credentials; shared mailboxes and aliases | 3 days |
| 3 | Client core: folders, paged list, read popup, compose, reply and forward, attachments | 5 days |
| 4 | Search, junk training, push updates, signatures, out-of-office, rules | 3 days |
| 5 | Phone and desktop access (app passwords, setup popup, Apple profile, autoconfig), health and backup integration, usability pass | 3–4 days |

**Total: roughly 3 weeks for v1.**


## 12. Built: what's different, and what's left (v0.1.0)

- **One container.** StudioHub runs one container per app and publishes no ports, so Stalwart
  is bundled in Inbox's image. The hub needs three small changes to run Inbox fully: publish
  the mail ports, route `mail.`/`autoconfig.`/`autodiscover.` hosts to Inbox, and send Inbox the
  account's sending password (docs/StudioHub-changes.md). Standalone installs need none of this.
- **Disabled vs leaving.** When StudioHub takes Inbox away from someone, their mailbox is
  switched off (mail kept). The Owner then chooses *Forward, then delete* under Mailboxes. On a
  standalone install, removing a person asks who gets their mail and starts the 90 days at once.
- **Notices** (mailbox nearly full, a leaver's mailbox about to be deleted) are placed straight
  into the person's Inbox, from postmaster@, so they arrive even before sending is set up.
- **Rules and out-of-office** are one Sieve script per mailbox, written by Inbox (a mailbox
  runs one script at a time). A rule's folder is the folder's path, a folder inside another
  after a "/" (`fileinto :create "Inbox/Archive"`, Stalwart's separator); a rule that labels
  mail adds the label's keyword (`addflag`).
- **Not in v1:** encryption (v2), calendar and contacts (Contact and Timekeeper own those),
  "last used" for phones.
