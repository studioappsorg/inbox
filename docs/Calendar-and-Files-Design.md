# Inbox: Calendar and Files

Design, 18 Dec 2026 (decisions confirmed the same day, §11). Adds a calendar and file storage to Inbox, both kept by the mail server
Inbox already runs (Stalwart 0.16.27, unmodified), and switches between Mail, Calendar and Files
from a toolbar down the right-hand side.

## 1. Why

Stalwart is a mail *and* collaboration server. The same accounts, the same storage allowance and
the same backups already cover calendars and files; Inbox just doesn't show them yet. Adding them
gives each person their mail, their diary and their documents in one place, on the web and on
their phone, at no extra cost and with nothing else to install.

What Inbox uses, all over JMAP (the way it already talks to the mail server):

| Feature | JMAP | Also for phones and desktops |
| --- | --- | --- |
| Calendars | JMAP for Calendars | CalDAV (with scheduling) |
| Files | JMAP for File Storage | WebDAV |
| Address books (later) | JMAP for Contacts | CardDAV |
| Sharing | JMAP Sharing | WebDAV ACL |

Iteration 0.6 starts by checking that 0.16.27 advertises each of these capabilities (the JMAP
session lists them). If one is missing there, it waits for the Stalwart upgrade (§9).

## 2. The layout

```
┌───────────────────────────────────────────────────────────────────────┬────┐
│ ✉ Inbox    My settings   Settings                                     │    │
├──────────────┬───────────────────────────────────────────────────────┬┴────┤
│ Left panel   │ Centre                                                │ ✉  │ Mail
│ (follows the │ (follows the tool and what's chosen on the left)      │ 📅 │ Calendar
│  tool)       │                                                       │ 📁 │ Files
│              │                                                       │    │
│              │                                                       │    │
│              │                                                       │    │
└──────────────┴───────────────────────────────────────────────────────┴────┘
```

- **The right-hand panel becomes a toolbar**: a narrow strip (about 56px) of large buttons, an
  icon with its name under it, the current one highlighted. Top to bottom: **Mail**, **Calendar**,
  **Files**. It's always there on a computer; it doesn't fold away or resize.
- **The left panel follows the tool**: Mail shows the folders and labels (as now); Calendar the
  calendars to show; Files the folder tree.
- **The centre shows the detail** for what's chosen on the left.
- **No How to panel** in Inbox: most people know how to use email, and the manual covers the
  rest. The How to text (`web/src/help.tsx`) is removed with it.
- Each tool has its own address, so the browser's back button and bookmarks work:
  `/mail/<box>?folder=…` (as now), `/calendar?view=week&date=2026-12-21`, `/files/<space>/<path>`.
  The last folder or calendar view is remembered per tool, so switching back lands where you were.
- **My settings** and **Settings** stay in the bar across the top. My settings gains Calendar
  (working hours, first day of the week, default reminder) and Files has nothing to set.
- **Phones**: the toolbar becomes a bar along the bottom (Mail, Calendar, Files); the left
  panel is a drawer, as now.
- The kit gets the toolbar as a component (`ToolRail`), so another app can use the same pattern.

## 3. Mail

Unchanged, apart from losing the How to panel. Two small links to the new tools:

- A meeting invitation shows as a card at the top of the message: the event's title, time and
  place, who's going, and **Accept**, **Maybe**, **Decline**. The event is already in the calendar
  as *not yet answered*; answering sends the reply and updates it.
- On an attachment: **Save to Files** (choose the folder). When writing: **Attach from Files**
  beside 📎 Attach.

## 4. Calendar

### Left panel

- **+ New event** at the top (like ✎ New message).
- A small month to jump to a day; the days with events are dotted.
- **My calendars**: each with a tick box (show or hide) and its colour; ⋯ to rename, recolour,
  share or delete; **+ New calendar**.
- **Shared with me**: calendars others have shared, and team calendars (one per StudioHub team,
  made and shared by Inbox), ticked the same way.
- **From Bookings** (when Bookings is installed): your appointments and classes, read-only,
  ticked like the rest (§6).

### Centre

- **Day**, **Week** (the default) and **Month**, with ‹ Today › to move. Week and Day show the
  hours, with time outside your working hours shaded; the view is sized to the window so the
  working day shows without scrolling, the rest a scroll away.
- Events are coloured by calendar. Click an empty time (or drag over it) to start a new event at
  that time; drag an event to move it or its bottom edge to change its length (your own events
  only).
- **Click an event to open it in a pop-up** (the apps' rule): title, when, where, video link,
  notes, attendees and their answers, reminders. **Edit**, **Delete**, and for invitations
  Accept, Maybe, Decline. A repeating event asks *This one* or *All of them*.

### New or edited event (pop-up)

Title; calendar; all day, or start and end (with the time zone if it isn't yours); repeats (none,
daily, weekly on days, monthly, yearly, until a date); where; video link; notes; reminders.

**People** adds attendees from the address book or typed. Beside them, their free and busy times
for that day, from the mail server (anyone in the business; outsiders show nothing), with
**Find a time** stepping to the next slot that suits everyone. Saving sends the invitations:
inside the business through the server, to outsiders by email.

> **To check in 0.7:** invitations to outsiders go as email (iMIP) from the mail server. Inbox
> sends everything through the business's provider (§0.1.0), so the server's own sending must be
> pointed at the same route. If it can't be, Inbox builds and sends the invitation email itself.

### Reminders and phones

- Reminders are sent by the mail server as email, so they arrive with the app closed. The browser
  also shows a notification while Inbox is open.
- **Phones**: the app password a phone already has opens its calendars too. The iPhone profile
  gains the CalDAV settings; the Android page gains the calendar address with a copy button. Apple
  Calendar, Google Calendar (with DAVx⁵) and Thunderbird all work.

## 5. Files

### Left panel

- **Upload** (choose files) and **+ New folder** at the top.
- **My files**, then **Shared** (team spaces, one per StudioHub team, and folders others share),
  each a tree: ▸ opens a folder's folders, clicking its name opens it in the centre. The folder
  open in the centre is highlighted and its tree is open down to it.
- At the bottom, the storage used: a bar and *1.2 GB of 5 GB*, the same allowance as the mail
  (the server counts both together).

### Centre

- The path across the top (*My files › Clients › Acme*), each part a link.
- **Folders first, then files**, in any folder, top level or bottom. Columns: name (with an icon
  for its type), size, changed, and who changed it in a shared space. Sorted by name; click a
  heading to sort by it.
- A page at a time, sized to the window, with the kit's back, next and jump-to-page buttons: no
  scrolling. Tick boxes on each row, with **Move**, **Download** (several make a zip) and
  **Delete** ("Are you sure?") under the list, as in the other apps.
- **Drag and drop** files (or folders, which keep their folders) anywhere on the centre to upload
  them into the folder that's open. While dragging, the centre shows *Drop to upload to Acme*.
  Each upload shows its progress in a row at the top; a name that's already there asks
  **Replace** or **Keep both**. Dropping onto a folder's row puts them in that folder.
- **Click a file to open it in a pop-up**: a preview for pictures, PDFs and text; for others its
  details. **Download**, **Rename**, **Move**, **Delete**, and **Email it** (a new message with it
  attached).
- **Search** above the list finds files by name and by the words inside them (PDF, Word, Excel,
  OpenDocument, EPUB, RTF), in this folder and below. *Built (0.10): by name only, anywhere in the
  space; Stalwart 0.16 has no full-text search for files, so the words inside wait for the 1.x
  upgrade (§9).*
- A folder's ⋯ (left panel or row): rename, move, share, delete.

### Desktops and phones

*Built (0.10): the mail server's WebDAV isn't on the internet by itself, so Inbox passes
`https://mail.<domain>/dav/…` (and `/.well-known/caldav`, `/.well-known/carddav`) through to it
(`dav.py`); behind StudioHub the hub's gateway lets `/dav/*` through on the app's host names.*

The same app password opens the files in Finder (Go › Connect to Server) or Windows Explorer (Map
network drive), and in phone file apps that speak WebDAV. My settings › Phones and apps shows the
address.

### Not in this design

- **Links for anyone** (share a file with someone outside the business): the mail server has no
  public links. Inbox could serve them itself (a link that expires, counted downloads); left for
  later, and only if needed, since sending the file by email covers most cases.
- **Files customers download** stay in Members; Files is for the business's own people.

## 6. Working with the other apps

- **Bookings**: appointments and classes go onto each team member's calendar in Inbox (read-only,
  in a *From Bookings* calendar), and Bookings reads their busy times from it, so nothing is
  booked over a dentist's appointment someone put in their calendar. Through StudioHub, as the
  apps already talk: a new action in each app. *Built (0.11): Inbox answers Bookings'
  `calendar.put`, `calendar.remove` and `calendar.busy` (booked.py); Bookings sends what changed
  and reads busy times every few minutes (Bookings 0.32).* The mail server's own booking pages aren't used:
  Bookings already does that.
- **Contact** (later): a copy of Contact's people in each person's address book, kept up to date,
  so To and People fill in as you type, phones have them, and mail from them is trusted by the
  spam filter. Contact stays where contacts are kept and changed.
- **StudioHub teams**: each team gets a shared calendar and a shared files space, with its members
  added and taken off as the team changes.
- **Demo**: Swan River Yoga's instructors get their classes in the calendar and a few files
  (timetable PDF, pose sheets) in a team space.

## 7. Server side (Inbox's API)

As with mail, the browser never talks to the mail server: Inbox's API does, signed in as the
person. New routes, all under `/api/v1`:

- `GET /calendars`, `POST/PATCH/DELETE /calendars/{id}`, sharing.
- `GET /events?from=&to=&calendars=` (repeats expanded for the range), `POST/PATCH/DELETE
  /events/{id}` (with `scope: this|all` for repeats), `POST /events/{id}/reply`,
  `POST /freebusy`.
- `GET /files/{space}/{path}` (a folder's folders and files, a page at a time),
  `POST /files/{space}/{path}` (upload, streamed, with progress), `PATCH` (rename or move),
  `DELETE`, `GET …?download=1`, `POST /files/zip`, `GET /files/search?q=`.
- Uploads go to the mail server as blobs, as attachments already do, then become files. The
  largest file is the mail server's blob limit (to check, and show in the error).

## 8. Encryption at rest

Two layers (decided 18 Dec 2026): the first for everything, on every install; the second a
choice each person can make for their mail.

### 8.1 Everything, by default: the server encrypts what it stores

Mail, calendars, files, Inbox's own databases and every backup are encrypted on disk. Everything
keeps working: search inside mail and files, phones' own apps, rules, spam filtering, reminders,
free/busy and Bookings.

What it protects against: a disk or snapshot that leaves the hosting provider, a copied data
folder, and backups, above all the off-site copies held by someone else (S3, B2, SFTP). What it
doesn't: someone who gets into the running server. A server that must restart by itself has to
be able to unlock its own data, so its key is on the server; that's the honest limit of this
layer, and the reason for §8.2.

- **The data folder** is an encrypted volume (LUKS2, AES-256), a file the installer makes and
  mounts where the app's data lives, unlocked at boot before Docker starts, with its key in a
  root-only file outside the data and outside every backup. The mail server's store, Inbox's
  databases and the files are all inside it, so nothing is written to disk unencrypted. Existing
  installs move into it with `inbox encrypt` (copied across, checked, then the old copy wiped).
- **Backups** are encrypted before they're written (age, X25519): the daily ones on the server
  and every off-site copy. They're made with the install's backup key, and the owner also gets
  a **recovery key** to keep somewhere safe (shown once, and as a file to download), which
  restores a backup on a new server when the old one is gone.
- **Belongs to the whole server, not just Inbox.** Every Studio app's data sits under
  /opt/studioapps, so the encrypted volume and encrypted backups are best done once, in
  studio-edge and StudioHub (whose off-site copies already cover every app). Inbox is the first
  to need it; the others get it the same way.
- **Hosted:** the same, with each account's folder and backups encrypted.

*Built (0.12): studio-edge 0.2.1 `studioapps encrypt` (LUKS2 file volume for /opt/studioapps,
`studioapps-data.service` before Docker, tested with real LUKS2 in its CI); new installs are
encrypted by the installers; backups are age-encrypted to the install's key and a recovery key
(Inbox `sealed.py`, StudioHub `sealed.py` for off-site copies).*

### 8.2 Per person, for mail: only I can read my mail

The ProtonMail promise, for those who want it. The mail server encrypts every message as it's
stored with the person's own public key; only their private key, which the server never holds
unlocked, can open it. Not even the owner or whoever runs the server can read it.

**Turning it on** (My settings › Privacy › *Only I can read my mail*):

1. Inbox explains what changes (below) and asks for a **mail passphrase**, separate from the
   sign-in password.
2. The browser makes an OpenPGP key pair (OpenPGP.js). The private key is locked with the
   passphrase in the browser, and only that locked copy is sent to Inbox to keep, so it follows
   the person to their other computers without Inbox being able to open it.
3. The person downloads a **recovery file** and ticks that they've kept it. Without the
   passphrase or that file, encrypted mail can never be read again: not by them, not by the
   owner, not by support.
4. Inbox registers the public key with the mail server and turns on its encryption for the
   mailbox. From then on every message stored, arriving or sent (the copy in Sent, and drafts),
   is encrypted.
5. Optionally, **Encrypt my existing mail**: Inbox encrypts the mail already there with the
   public key (which needs no passphrase) in the background, and shows its progress.

**Reading:** the first encrypted message in a session asks for the passphrase; the browser
unlocks the private key and keeps it in memory for the session (or until the computer sleeps),
and decrypts each message in the browser. The server only ever passes on encrypted mail.

**What changes for that person** (said plainly before they turn it on):

- Search finds mail by sender, subject and date, not by words inside messages. (Subjects and
  senders aren't encrypted, as with Proton.)
- Phones' and desktops' own mail apps show encrypted messages as an attachment they can't open,
  unless the app supports OpenPGP (Thunderbird; FairEmail with OpenKeychain on Android); My
  settings › Privacy has **Download my key** for those.
- Rules, spam filtering and the out-of-office reply still work: the server does them as mail
  arrives, before encrypting it.
- Mail is readable by the server for the moment it arrives, until it's encrypted and stored.
- Shared mailboxes can't use it (one key per mailbox; several people read a shared one).
- Calendar and Files aren't covered by this; they have §8.1.

**Turning it off:** new mail is stored unencrypted again; mail already encrypted stays encrypted
and still opens with the passphrase. **Change passphrase** re-locks the private key in the
browser.

> **To check first:** how 0.16.27 takes the public key and switches encryption on for an
> account (JMAP `x:PublicKey/set` and `x:AccountSettings/set` in current releases, which an
> admin may call for any account). Stalwart 1.0.2 changed this, and on that upgrade accounts
> with encryption on are switched to *Disabled* until their key is chosen again, so the
> Stalwart 1.x upgrade (§9) must turn it back on for each of them before any mail arrives.

*Built (0.13): Stalwart 0.16.27 takes the key as `x:PublicKey` and turns it on with
`x:AccountSettings.encryptionAtRest` = `{"@type": "Aes256", "publicKey": …}`, both callable by the
person's own login. It encrypts mail delivered by SMTP, but not messages created or imported over
JMAP or appended over IMAP (whatever `encryptOnAppend` says), so Inbox encrypts those itself with
the public key (`privacy.py`, OpenPGP/MIME made the same way, with Sequoia) and re-imports them:
sent copies, drafts and the existing mail. The browser decrypts with OpenPGP.js.*

## 9. Stalwart version

Everything above is in 0.16 (§8.2 to be checked first). Later Stalwart releases (the 1.x line) add meeting polls (1.3),
rooms and equipment with their own calendars, and Exchange/Outlook support (1.2). Moving Inbox to
1.x needs its own iteration (a migration of the mail server's data, tested on a copy). Worth doing
after this, not as part of it.

## 10. Iterations

| Version | What | Done when |
| --- | --- | --- |
| 0.6.0 | **The toolbar.** ToolRail in the kit (studioapps-common 0.8.0); Mail, Calendar and Files buttons; the How to panel removed; the bottom bar on phones; Calendar and Files show *coming next*. Check the JMAP capabilities in 0.16.27. | Mail works as before from the toolbar |
| 0.7.0 | **Calendar: see and make.** Left panel, Day/Week/Month, events in pop-ups, new and edited events, repeats, reminders, your own calendars. Check invitation sending (§4). | Make, move and delete events; they show on a phone added by hand |
| 0.8.0 | **Calendar: people.** Attendees, free/busy and Find a time, invitations in and out, the invitation card in Mail, sharing, team calendars. | An invitation between two people and to an outside address, answered both ways |
| 0.9.0 | **Files: browse and upload.** Tree, folders first, pages, drag-and-drop upload with progress, pop-up preview, rename, move, delete, zip download, storage bar. | Upload a folder of files by dragging; nothing on screen scrolls |
| 0.10.0 | **Files: everywhere.** Search inside files, team spaces and sharing, Save to Files and Attach from Files, Finder/Explorer and phones. | A file saved from an email opens in Finder |
| 0.11.0 | **Together.** Bookings on calendars and busy times back to Bookings (with a Bookings release), the Demo's calendars and files, the phone profile with calendars. | A Bookings appointment shows in the instructor's calendar; a busy time blocks a booking |
| 0.12.0 | **Encrypted at rest** (§8.1), with studio-edge and StudioHub for every app: the encrypted data volume, `inbox encrypt` for existing installs, encrypted backups and off-site copies, the recovery key. | A copied data folder or backup shows nothing readable; a backup restores on a new server with the recovery key |
| 0.13.0 | **Only I can read my mail** (§8.2): keys made in the browser, the passphrase and recovery file, reading in the browser, Encrypt my existing mail, Download my key, turning off. | Mail to an encrypted mailbox is unreadable on the server and opens in Inbox and Thunderbird |
| later | Contact address-book sync; Stalwart 1.x (meeting polls, rooms); links for anyone. | |

## 11. Decisions (confirmed 18 Dec 2026)

1. **Week** is the calendar's opening view.
2. **One storage allowance** for mail and files together (the server's way); 5 GB stays the
   default.
3. **Team calendars and file spaces** are made automatically for each StudioHub team, with its
   members added and taken off as the team changes.
4. Bookings' appointments are **read-only** in Inbox; they're changed in Bookings.
   *Built (0.8): a "team" is one of Inbox's shared mailboxes (info@, classes@), whose members the
   mail server already knows, so its calendar and files space come with it in standalone Inbox
   and behind StudioHub alike. Linking StudioHub's own teams to them is left for when the hub
   tells apps about its teams.*
5. **No How to panel** in Inbox; the manual covers it.
6. **Encryption at rest for everything, by default** (§8.1), done for the whole server in
   studio-edge and StudioHub.
7. **Only I can read my mail** as each person's own choice, for mail only (§8.2).
