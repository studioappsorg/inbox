# Inbox: more than one domain — design

*19 Dec 2026. Inbox can receive and send mail for several domains, e.g. yogastudio.com.au and
yogaretreats.com.*

---

## 1. Decisions

| Question | Decided |
| --- | --- |
| The primary domain | On its own: chosen in Inbox at set-up. **Under StudioHub: the hub's**, from its Business settings, and locked in Inbox. Every other Studio app uses only the primary. |
| Other domains | **Inbox's own** (Settings › Domains), on its own or under StudioHub. No other app sees them. |
| How their mail arrives | Through the primary's mail server: every domain's MX is **mail.<primary domain>**. |
| Choosing the From address | **Each message.** Compose has a From list: the mailbox's own address and every alias. |
| Catch-all | **Yes, per domain**: mail to an address nobody has goes to the mailbox chosen. Off by default. |
| Mail server | Stalwart, unmodified. Each domain is a Stalwart domain; its catch-all is Stalwart's `catchAllAddress`. |
| Sending | Unchanged: every domain leaves through the sending provider, which must have the domain verified too (its SPF and DKIM). |

## 2. What it looks like

**Settings › Domains** (owners):

- The list of domains. One is the **primary**: new people get `firstname@` on it. On its own,
  **Make primary** moves that to another domain (existing addresses stay as they are).
- **Add domain**: type it; Inbox adds it to the mail server and shows the DNS records to add
  (or adds them through Cloudflare when a token is set).
- Each domain shows its DNS records and whether they're right (**DNS**), its **catch-all**
  (returned to the sender, or a mailbox), and **Remove**.
- Remove is refused while any mailbox or alias uses the domain; the message lists them.
- When a domain is added, the first owner's mailbox also gets `postmaster@` and `abuse@` on it
  (mail servers are expected to have both).

**Mailboxes** (owners): a mailbox's address and its aliases can be on any domain, so jane@ on
two domains both arrive in Jane's one mailbox. Adding a person or shared mailbox has a domain
list beside the address, set to the primary.

**Compose**: a **From** list when the mailbox has more than one address. A reply starts From the
address the message was sent to, when that's one of yours; otherwise the mailbox's own address.

## 3. DNS for each domain

| Record | Primary domain | Other domains |
| --- | --- | --- |
| MX → the mail server | ✓ | ✓ |
| SRV `_imaps._tcp`, `_submission._tcp` → the mail server | ✓ | ✓ |
| CNAME `autoconfig.`, `autodiscover.` → the mail server | ✓ | — |
| SRV `_autodiscover._tcp` → Inbox's own address (443) | — | ✓ |
| SPF (and DKIM) from the sending provider | checked | checked |

Every domain uses the **same mail server name** (`mail.<primary domain>`), so there's one
certificate, and phones connect to the same server whatever the address. The other domains
don't get `autoconfig.`/`autodiscover.` host names, because those would each need a site and a
certificate of their own on the server; Outlook finds its settings through the
`_autodiscover` SRV record instead, and other mail apps through the `_imaps`/`_submission` ones.

## 4. Under StudioHub

- **The primary domain is the hub's.** Inbox takes it from the Business settings the hub sends
  (`PUT /_studio/accounts/{a}/settings`): `profile.domain`, or failing that the domain of
  `sending.from_email`. It's then locked in Inbox ("Set in StudioHub"), and every other Studio
  app goes on using only that domain.
- If the hub's domain changes and addresses already use the old one, nobody's address changes:
  the old domain stays as another domain, and the hub's becomes the primary for new people.
- **Other domains are Inbox's alone**, added in Settings › Domains. Their mail comes in through
  `mail.<primary domain>`, like the primary's.
- StudioHub needs one change: a domain field in its Business settings, sent as
  `profile.domain` (StudioHub-changes.md §4). Until then, the domain of its sending From
  address is used.

## 5. How it's built

- **New table `domains`** (migration 005): name, the mail server's id, primary or not, the
  catch-all mailbox. `mailboxes` and `aliases` get a `domain_id`, and an address is unique per
  domain rather than overall. An existing install's domain becomes its default domain.
- The settings group `mail` keeps the **primary** domain's name, so the code that only needs the
  primary (notices, Passwords' sender, the demo) is unchanged.
- **Routing**: every domain leaves through the account's sending provider route.
- **Passwords**: sign-up is allowed for every domain here, not just the default.
- **Catch-all**: kept on the mail server's domain as the chosen mailbox's address. It's
  updated when that mailbox's address changes, and switched off when the mailbox is deleted.
- **Sending From an alias**: the draft carries `from`, which must be one of the mailbox's
  addresses. Inbox makes the mail server identity for it the first time it's used.

## 6. Not in this version

- Renaming a domain (add the new one, move addresses, remove the old one).
- Separate signatures per From address.
- DKIM signing by Inbox's own mail server (mail still leaves through the sending provider, which
  signs it).
