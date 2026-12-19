# Inbox: Contacts — design

*19 Dec 2026. A tool on Inbox's vertical toolbar, straight under Mail.*

---

## 1. What it is

An address book for each mailbox: a contact is a **name and an email address**.

- **Contacts** on the toolbar, under Mail. It opens on the left to whose contacts they are:
  *My contacts*, and each team (shared mailbox) the person is in, whose contacts everyone in
  the team shares.
- In the middle, the contacts by name, with a search (name or address, as you type). On the
  right, the open contact: its **Name** and **Email** to change, **✉ Write** (a new message to
  them), and **Delete**.
- **+ New contact** adds one by hand: a name (optional) and an email address.
- **From a message:** beside each address in a message (From, To, Cc) that isn't a contact yet
  there's **+ Contact**. One press adds it, with the name the message gave. It's added to the
  mailbox being read (a team's message → the team's contacts).
- **Writing:** To, Cc and Bcc suggest contacts as you type, by name or address; click, Enter or
  Tab picks one.
- The same address can't be a contact twice in one address book.

## 2. Where contacts are kept — the decision

In the **mail server's own address book** for the mailbox (Stalwart, JMAP for Contacts), not in
Inbox's database. So:

- the same contacts are on phones and computers set up with the account (CardDAV, which Inbox
  already passes through at `/dav/card/`); the iPhone set-up profile now adds the contacts
  account too;
- an edit on the phone shows in Inbox, and the other way round;
- they're in the mail server's backups and encryption at rest, like mail, calendars and files.

Cards made on a phone can carry more than a name and one address (several addresses, phone
numbers). Inbox shows the first address and the phone numbers, changes only the name and the
first address, and leaves the rest of the card as it was.

## 3. Not in this version

- Groups or lists of contacts.
- Importing or exporting contacts (vCard, CSV); phones can do both through CardDAV meanwhile.
- Contact (the Studio Apps CRM): Inbox's contacts are each person's or team's address book for
  writing mail; Contact stays the business's customer records. Linking the two can come later.

## 4. API

`/api/v1/contacts/{box}` (box: the person's own mailbox or a team's they're in):

| Call | Does |
| --- | --- |
| `GET ?q=` | the contacts by name; `q` matches parts of the name or an address |
| `POST {name, email}` | add one (409 if the address is already a contact) |
| `PATCH /{id} {name?, email?}` | change the name or first address |
| `DELETE /{id}` | delete one |
| `POST /known {emails}` | which of these addresses are already contacts |
