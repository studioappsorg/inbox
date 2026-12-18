# Inbox: Calendar and Files

Design, 18 Dec 2026 (decisions confirmed the same day, §10). Adds a calendar and file storage to Inbox, both kept by the mail server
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
session lists them). If one is missing there, it waits for the Stalwart upgrade (§8).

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
  OpenDocument, EPUB, RTF), in this folder and below.
- A folder's ⋯ (left panel or row): rename, move, share, delete.

### Desktops and phones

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
  apps already talk: a new action in each app. The mail server's own booking pages aren't used:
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

## 8. Stalwart version

Everything above is in 0.16. Later Stalwart releases (the 1.x line) add meeting polls (1.3),
rooms and equipment with their own calendars, and Exchange/Outlook support (1.2). Moving Inbox to
1.x needs its own iteration (a migration of the mail server's data, tested on a copy). Worth doing
after this, not as part of it.

## 9. Iterations

| Version | What | Done when |
| --- | --- | --- |
| 0.6.0 | **The toolbar.** ToolRail in the kit (studioapps-common 0.8.0); Mail, Calendar and Files buttons; the How to panel removed; the bottom bar on phones; Calendar and Files show *coming next*. Check the JMAP capabilities in 0.16.27. | Mail works as before from the toolbar |
| 0.7.0 | **Calendar: see and make.** Left panel, Day/Week/Month, events in pop-ups, new and edited events, repeats, reminders, your own calendars. Check invitation sending (§4). | Make, move and delete events; they show on a phone added by hand |
| 0.8.0 | **Calendar: people.** Attendees, free/busy and Find a time, invitations in and out, the invitation card in Mail, sharing, team calendars. | An invitation between two people and to an outside address, answered both ways |
| 0.9.0 | **Files: browse and upload.** Tree, folders first, pages, drag-and-drop upload with progress, pop-up preview, rename, move, delete, zip download, storage bar. | Upload a folder of files by dragging; nothing on screen scrolls |
| 0.10.0 | **Files: everywhere.** Search inside files, team spaces and sharing, Save to Files and Attach from Files, Finder/Explorer and phones. | A file saved from an email opens in Finder |
| 0.11.0 | **Together.** Bookings on calendars and busy times back to Bookings (with a Bookings release), the Demo's calendars and files, the phone profile with calendars. | A Bookings appointment shows in the instructor's calendar; a busy time blocks a booking |
| later | Contact address-book sync; Stalwart 1.x (meeting polls, rooms); links for anyone. | |

## 10. Decisions (confirmed 18 Dec 2026)

1. **Week** is the calendar's opening view.
2. **One storage allowance** for mail and files together (the server's way); 5 GB stays the
   default.
3. **Team calendars and file spaces** are made automatically for each StudioHub team, with its
   members added and taken off as the team changes.
4. Bookings' appointments are **read-only** in Inbox; they're changed in Bookings.
5. **No How to panel** in Inbox; the manual covers it.
