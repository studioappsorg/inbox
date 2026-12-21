# Inbox: Notes and Passwords — design

*19 Dec 2026. Two more tools on Inbox's vertical toolbar, after Mail, Calendar and Files.*

> **Update, 21 Dec 2026:** Passwords was taken out of Inbox in 0.31.0. The Passwords part of this design is kept only as a record.

---

## 1. Notes

### 1.1 What it is

Notes that work like Apple Notes, kept in the cloud with the rest of your mail.

- **Three columns:**
  - folders on the left;
  - the notes in the open folder, newest edit first, showing each note's title, date and first line;
  - the open note on the right.
- **Writing:**
  - the first line is the title;
  - text can be bold, italic, underlined or struck through, as headings, bulleted or numbered lists, **checklists**, links or quotes;
  - pictures and attachments can be dropped in.
- **Saving:** a note saves as you type. Nothing to press.
- **Pinned notes** stay at the top of their folder.
- **Search** across every note, including the words inside them.
- **Folders:** you can make, rename and delete them, and drag notes between them. There's a *Recently deleted* folder that keeps notes for 30 days.
- **Quick note:** a ✎ button on the toolbar starts a new note from anywhere in Inbox.
- **Locked notes:** you can lock a note with your mail passphrase (the one from *Only I can read my mail*). A locked note is encrypted in your browser, and nobody else can read it, not even whoever runs the server.
- **Team notes:** a shared mailbox (e.g. *Front desk*) has its own Notes folder, which everyone in that team can see and edit.
- **On a phone:** one column at a time. You go into a folder, then into a note, with a back arrow to return.

### 1.2 Where notes are kept — the decision

| | **A. In the mailbox's Notes folder** (recommended) | **B. In Inbox's own database** |
|---|---|---|
| Phone and Mac | **Show up in Apple Notes** on iPhone, iPad and Mac, under the Inbox account, and in other apps that read IMAP notes. Edits in either place sync both ways. | Only in Inbox, in the browser. |
| Backups, encryption at rest, moving servers | Same as mail: already handled. | Needs adding to Inbox's own backups. |
| Rich features | Checklists, pictures and locked notes work fully in Inbox. In Apple Notes, checklists show as plain lines and locked notes as "encrypted". | Everything works, but only in Inbox. |
| Storage | Counts towards the mailbox's storage, like mail and files. | Inbox's disk, uncounted. |

Each note is stored as a message in a **Notes** folder of the mailbox, in the format Apple uses for notes over IMAP. This is how Apple Notes keeps notes in a Gmail or iCloud mail account. Search uses the mail server's own full-text index. **I recommend A**: your notes are on your phone with no extra app.

---

## 2. Passwords

### 2.1 What "extremely secure" has to mean

The attacks in the news break into the *server* or the *company*: LastPass's vault backups, password resets after a support-desk scam, and stolen sessions. So the design assumes the server **will** be broken into one day, and makes that useless to the attacker:

1. **Zero knowledge.** Passwords are encrypted on your own device with a key made from your **master password**. The master password never leaves your device, and the server only ever holds scrambled data. Not the business owner, not us, and not anyone who copies the server can read a password.
2. **Slow to guess.** The key is made with **Argon2id**, which is deliberately slow and memory-hungry. Guessing a good master password from a stolen copy would take longer than anyone has.
3. **Two-step sign-in is required:** an authenticator app, or a passkey or security key. A stolen master password alone isn't enough.
4. **No reset that would open the vault.** Nobody can reset a forgotten master password into an existing vault: not the owner, not support. Instead you keep an **emergency kit** (recovery code), and the owner can be made a trusted **emergency contact**, with a waiting period you can cancel.
5. **The code that decrypts shouldn't come from the server.** Even a perfectly encrypted vault is at risk if the server is hacked and sends booby-trapped code to your browser. So the safest way in is an **app or browser extension** whose code comes from the app store, not from the server.
6. **Small attack surface:**
   - no public sign-up;
   - the admin panel turned off;
   - website icons never fetched by the server, which closes the server-side request forgery bugs reported in 2026;
   - repeated sign-in attempts are rate limited;
   - every sign-in and change is logged;
   - the vault data stays encrypted in Inbox's encrypted backups.

### 2.2 How to build it — the decision

| | **A. Bundle Vaultwarden, used with the Bitwarden apps** (recommended) | **B. Write our own vault in Inbox** |
|---|---|---|
| What it is | Vaultwarden, unmodified, run inside Inbox's container just as Stalwart is. It's open source (AGPL-3.0) and compatible with **Bitwarden's** official apps. | A new password vault inside Inbox, with our own encryption code. |
| Autofill | **Yes.** Bitwarden's browser extensions (Chrome, Safari, Firefox, Edge) and phone apps (iPhone, Android) fill passwords and passkeys into websites and apps. | No. You copy and paste from the browser until we build extensions and phone apps, which are years of work. |
| Point 5 above | **Met.** Bitwarden's apps are independently audited and come from the app stores. | Not met: the decrypting code is served by our server, which is exactly what an attacker would change. |
| Proven | Bitwarden's encryption has been audited repeatedly. Vaultwarden is widely used and patches security reports quickly; it had several in 2026, all fixed (latest 1.37.5, Nov 2026). | New, unaudited code. One mistake defeats the point. |
| Fits Inbox | A **Passwords** tool in the toolbar sets up each person's vault, shows the apps to install, opens the web vault, and lets the owner set rules. | Fully our own look. |
| Keeping it safe | Inbox pins Vaultwarden's version, and a new Inbox is released whenever Vaultwarden has a security fix. | All on us, forever. |

**I recommend A.** For a password manager, autofill and well-audited code matter far more than a matching look. Writing our own vault would be the less secure choice.

### 2.3 How A works in Inbox

- **Where:**
  - Vaultwarden runs beside Stalwart in Inbox's container, started and watched by Inbox;
  - its data is in `/data/passwords`, inside Inbox's encrypted backups;
  - the server address for the apps is `https://<inbox address>/passwords`.
- **Who:** the owner turns Passwords on for the business, then for everyone or chosen people. Each gets an invitation by email from Inbox's own mail server, and chooses a master password in the vault.
- **The Passwords tool**, in Inbox's own look:
  - **Status:** whether you're set up, and whether two-step sign-in is on.
  - **Get the apps:** QR codes and links for the browser extension and phone apps, plus the server address to type in.
  - **Open the web vault:** for when you're on a computer without the extension.
  - **Team vaults:** the business is an *organisation* in the vault. Each team, such as *Front desk* or *Instructors*, gets a shared collection, so a shared login is in one place and can be withdrawn when someone leaves.
  - **For the owner:** the rules are a minimum master-password strength, two-step sign-in required, and an emergency contact. There's also who is set up, and **Remove** for someone who leaves, which takes away their access to team vaults straight away.
- **Phones:** in the Bitwarden app you choose *Self-hosted* and enter the server address once. Autofill then works in Safari and in apps.

---

## 3. Order of work

| Version | Work | Done when |
|---|---|---|
| 0.19 | **Notes, basics.** The Notes button on the toolbar, folders, the list, the editor (formatting, checklists), autosave, pinned notes, search, Recently deleted. Stored as A or B above. | Notes made in Inbox appear in Apple Notes on an iPhone (A) |
| 0.20 | **Notes, more.** Pictures and attachments, dragging between folders, quick note, team notes, the phone layout. | |
| 0.21 | **Locked notes**, with the mail passphrase. | |
| 0.22 | **Passwords, the server.** Vaultwarden bundled and pinned; signups off, admin panel off, icons off, rate limits; the `/passwords` address; included in backups; rehearsed in CI with the Bitwarden command-line client. | A login saved by the Bitwarden CLI can be read back, and the server only ever holds encrypted data |
| 0.23 | **Passwords, the tool.** Turning it on, invitations, the Passwords page (status, apps, web vault), team vaults from Inbox's teams, removing a leaver. | |
| 0.24 | **Passwords, the rules.** Two-step sign-in required, master-password strength, emergency contact, the sign-in log; an outside security check before it's offered to customers. | |

Notes first: it's quicker and lower-risk, and Passwords then reuses the toolbar and set-up pieces.
