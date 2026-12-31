# Changelog

## 0.48.3 (1 Jan 2027)

- **A sent email no longer leaves its draft behind.** If the connection dropped, or a phone switched
  apps, just after pressing Send, the email went but Inbox didn't hear that it had. It kept the
  message open and autosave put the draft back. It now checks, then closes the message as sent.
- **One message is one draft.** Every message has its own lasting name from the moment it's begun, and
  each save takes the place of the last one by that name. If the server stumbled part way through a
  save, that copy used to stay, and the next save made a second.
- **Pictures stay in reopened drafts.** Without encryption, the pictures in a draft opened again were
  lost the second time it saved itself.
- **Photos no longer use up the hourly upload limit.** A picture was sent again with every save, and
  after about 20 saves with a photo the mail server refused more. It's now sent once. A message with
  big pictures or files saves itself a little less often.
- Opening a draft shows "Opening…" straight away, and doesn't upload its attachments again.
- **Pressing Send again can't send it twice.** Inbox recognises a message that already went, even if
  the first try is still under way. If you've changed it since, it says so.

## 0.48.2 (1 Jan 2027)

- **Encrypted drafts with attachments open again.** They failed with "Couldn't reach Inbox" or
  "Something went wrong": Inbox's own security policy stopped the page reading the files it had just
  decrypted. The same goes for files in locked notes when the note was saved again.
- **A draft that can't be opened can't be overwritten.** It used to show as a blank message, and
  saving that replaced the draft. It now says it couldn't be opened, with Try again.
- **Reopened drafts keep their attachments.** Without encryption, a draft opened again showed none,
  and saving it dropped them.
- **The installed app picks up new versions.** A phone keeps an app in memory for days, and Inbox went
  on running the version it was opened with. It now checks when you come back to it: with nothing
  open it reloads by itself, and otherwise offers to. The same goes for a tab left open.

## 0.48.1 (1 Jan 2027)

- **"Failed to fetch dynamically imported module" no longer keeps encrypted mail shut.** If the
  connection dropped just as Inbox fetched its decryption code, that failure was remembered and no
  encrypted message or locked note opened until the page was reloaded. It's now tried again.
- For anyone whose mail is encrypted, that code is fetched as Inbox opens, so it's already there.
- If it really can't be loaded, Inbox says whether it's the connection or the page needs reloading.

## 0.48.0 (31 Dec 2026)

- **Drafts save themselves**, every 10 seconds while there's something new, and straight away when
  Inbox goes out of sight (switching apps on a phone, say). The window says when the draft was last
  saved, or that it's trying again. A half-typed address is left out until it's finished.
- **Notes don't lose changes when the connection drops.** A save that failed used to be forgotten
  until you typed again, and lost if you opened another note. Now it's kept and tried again every
  few seconds, even if you've gone to Mail, and the note says it isn't saved yet.
- **Closing the page with something unsaved asks first**, for messages and notes.
- Trying again never leaves a second copy, even when the first save worked and only its answer was lost.
- Moving a saved draft to another mailbox with From no longer leaves the old one behind.

## 0.47.0 (31 Dec 2026)

- **Notifications for new email and calendar reminders**, on phones and computers, even when Inbox is
  closed. My settings > Notifications turns them on for the device you're using; tapping one opens
  that email, or that day. On an iPhone or iPad, put Inbox on the Home Screen first (iOS 16.4 or
  later). For Inbox on its own; not behind StudioHub yet.
- **Only what matters.** New email in your Inbox folder, never Junk or what a rule files elsewhere.
  Several arriving together make one notification. Shared mailboxes are off until you turn each on.
- **Private if you want.** A device can show only that there's something new. If only you can read
  your mail, new email never says who it's from.
- **No service to sign up to.** Inbox sends them itself, encrypted for the device. Signing out or
  changing your password stops them; a lost phone can be turned off from another device.
- Reminders still come by email too. A device with calendar reminders on isn't told about the email.

## 0.46.0 (31 Dec 2026)

- **My Vault locks everything but names.** Websites, usernames and email addresses, bank details,
  card expiry dates and all notes are now locked with your passphrase, as passwords already were, so
  nobody else can read them, Inbox's server included. While My Vault is locked only each item's name
  and kind (login, card…) show.
- **What you've already saved is locked the same way** the first time you open My Vault after
  updating. There's nothing to do.
- Opening an item asks for your passphrase if My Vault is locked. Searching looks in names while it's
  locked, and in websites, usernames and notes too once it's open.
- When My Vault locks itself after 15 minutes, an item left open on the screen closes.
- Every item needs a name. A login used to take its website's, which would now be readable.

## 0.45.1 (31 Dec 2026)

- **"Couldn't reach Inbox" no longer takes over the mail screen.** One missed refresh (a computer
  waking up, Wi-Fi changing, Inbox restarting) replaced your mail with that message until the page
  was reloaded, and closed any message being written. Your mail and open windows now stay, the
  status bar says "Reconnecting…", and Inbox keeps trying until it's back.
- **New mail keeps arriving by itself** after the connection drops: live updates come back, where
  before they stopped until the page was reloaded.
- Reading is tried again for a moment before anything is said. Sending and other changes aren't, so
  nothing is sent twice.
- A fault in Inbox itself no longer says to check your connection.

## 0.45.0 (24 Dec 2026)

- **Forward your mail.** My settings > Rules & forwarding, for everyone: forward every new email to
  another address, keeping a copy in Inbox or not, or add a rule that forwards only what it picks
  ("Forward it to"). Up to 5 addresses. Outside the business, a forwarded email comes from your
  address here and shows who wrote it, and Reply goes to them: sending providers turn away mail
  From anyone else's domain. Junk and returned mail aren't forwarded, and mail can't go round in
  a loop. An Owner sees where a mailbox forwards when they open it, and in Activity.
- **Removed addresses can be used again.** Owner > Mailboxes > Removed addresses (owners only) lists
  the addresses still kept after someone was removed, or for an invitation not accepted. Freeing
  a mailbox's address deletes it and its mail, once the address is typed; its other addresses can
  be freed on their own.
- **Fixed:** someone new couldn't be given a removed person's address even after the old mailbox was
  deleted ("Already here").
- **Fixed:** when a mailbox that leavers' mail was forwarded to is deleted, that forwarding stops.
- Switching a mailbox off stops any forwarding its person set up; switching it on starts it again.

## 0.44.2 (23 Dec 2026)

- **My Vault is as wide as Files**, setting it up included.
- **Upload is centred** under the drop area in Files.

## 0.44.1 (23 Dec 2026)

- **Contacts closes when you go somewhere else.** Choosing Mail, Calendar, Files, Notes, My Vault or
  a settings screen now closes it, as it does for everything else. On a phone, going from Contacts
  to another tool no longer lands in Mail.
- **The name menu opens over an open message or Contacts**, rather than behind it.
- **An Upload button in Files**, under the list where files are dropped, so it's there when the left
  panel is hidden. Dropping files in works as before. On a phone, file names have more room.

## 0.44.0 (23 Dec 2026)

- **On a phone, Inbox works like an app.** One bar at the top and the tools along the bottom, with
  only what's between them scrolling. A message, or one you're writing, fills the screen, with its
  buttons along the bottom and a back arrow; the phone's own Back closes it too. Write, Upload and
  New event float within reach, and boxes come up from the bottom.
- **Put it on your home screen.** On its own install, Inbox can be added to a phone's home screen or
  installed on a computer, and opens full screen from its own icon (My settings > Phones & apps, where
  setting up your files on a computer now opens in a box).
- **A signature for each address.** My settings > Signature has a list of your addresses: each uses
  your usual signature, its own, or none. Changing From while writing changes the signature.
- **Help beside My settings.** The left panel explains the tab you're on, what it's for and why you'd
  use it, in plain words, encryption above all.
- **Your name at the end of the top bar** opens a menu with Account and Sign out. The Sign-in tab in
  My settings is now called Account. The Note button is gone: Notes is on the toolbar.
- **An open message's buttons stay on one line.** All of them have words where there's room; in a
  narrower window Star, Mark unread, Junk and Delete are icons. Reply all shows only when the
  message went to someone else as well.
- **Full headers.** The </> button at the top of an open message shows them, with Copy.

## 0.43.0 (23 Dec 2026)

- **An open email takes the theme's colours.** The reader was always navy in dark mode; it now
  follows the background you've chosen (Charcoal, Black, Linen…), and so do Inbox's own emails.
- **No more broken-link logos.** Pictures held back, or missing from a message, show their
  description instead of a broken icon. The business's own logo in older emails always shows (the
  current one, if it's been changed). Pictures inside encrypted mail show, and pictures inside a
  message work behind StudioHub and carry on working after Inbox is updated.
- **Always send emails in dark mode.** A new choice in Owner > Email designs. Off, each email still
  comes in light and dark and follows the reader's mail app. Links in dark emails are now light
  enough to read, and the test of the sending settings has the same look as the other emails.
- **Appearance in one place.** The palette button's box now has everything: light or dark, the
  backgrounds, accent colour, text size and buttons. The tab in My settings is gone.
- **Owner and My settings line up.** Panels side by side start and end level, and every tab is as
  wide as the line under the tabs.
- **Business fits without scrolling.** The two logos line up, and Your website opens in a box.

## 0.42.2 (22 Dec 2026)

- **A new install's mail server always starts.** About one new install in 64 made an administrator
  password starting with `_`, which Stalwart takes for one already hashed: its mail server then
  never got set up ("The mail server didn't start"), however often it was restarted. Passwords are
  now letters and digits only, and an install stuck this way mends itself as it starts.
- For development: the checks take 2 to 3 minutes rather than 10, a release doesn't repeat checks
  that have passed on the same files, and the image keeps its Python packages between releases.

## 0.42.1 (22 Dec 2026)

- **The accent line stays in dark emails.** The line in your colour along the top of every email
  was lost where the reader's mail app is in dark mode.

## 0.42.0 (22 Dec 2026)

- **See whether the logo goes in the emails.** Owner > Email designs says, for the logo for
  light backgrounds and the one for dark, whether it goes inside every email, or couldn't be read
  (and the business's name shows instead). Behind StudioHub, the sign-in emails (invitations,
  password resets) are the hub's own: StudioHub 0.27.0 carries the logo inside those too.

## 0.41.0 (22 Dec 2026)

- **The logo shows behind StudioHub too.** StudioHub's logos are fetched from the hub once and
  carried inside every email, whichever way it's sent: Inbox's own sending, the hub's SMTP server,
  or the hub's relay or provider (which now sends Inbox's emails as they are, rather than in its
  own layout; needs StudioHub 0.26.0). An SVG logo is drawn as a PNG, as mail apps don't show SVG.
- **Light and dark.** Each email comes in both: light, and dark where the reader's mail app is in
  dark mode, each with its own logo (the one for light backgrounds, or the one for dark). With
  only one logo, it sits on a band of its own colour in the other mode. Inbox's own reader shows
  the dark version when Inbox is dark. Mail apps without a dark mode for email (Gmail) show the
  light one.
- **Pictures inside messages show in the reader.** Pictures sent in a message's text (cid:),
  logos included, were held back by the reader's frame, which can't send the sign-in cookie.
  They now come by a link signed for you for a few hours. A whole page's title no longer shows
  at the top of an email.

## 0.40.0 (22 Dec 2026)

- **The logo always shows in Inbox's emails.** It now travels inside the email itself instead of
  being fetched from Inbox's server, so it shows straight away, also in mail apps (Inbox's own
  among them) that hold back pictures from elsewhere until asked. With only a logo for dark
  backgrounds, it's shown on a dark band at the top. Behind StudioHub, emails that go through the
  hub's sending still link to the logo.

## 0.39.0 (22 Dec 2026)

- **Owner, as in AstrologyStudio.** On its own, the top bar's Settings is now **Owner**, set out as
  AstrologyStudio's Owner area: People, Activity, then Inbox's own sections, Mailboxes, Domains,
  DNS, Email, Email designs, Business, Files, Server and Backups. Branding is now Business, and
  Sending is now Email, with **Send a test** beside it. Behind StudioHub it's still Settings.
- **Email designs.** Every email Inbox writes can be changed: the invitation, the password reset,
  the My Vault export link, a mailbox nearly full, and a leaver's mailbox about to be deleted.
  Click one to change its subject and words, with a preview in light, dark and plain text, a test
  put in your own Inbox, and Reset to default. Who the emails are from (the business's name, or
  your own) and a reply-to address are set there too; the logo, colour and footer come from
  Business.
- **Colours, as in AstrologyStudio.** On its own, the top bar has the light/dark button and, beside
  it, a palette button that opens **Colours**: the light and dark backgrounds and an accent colour,
  with previews, Standard colours and Done, the same box as AstrologyStudio's.
- **Appearance, for each person, on its own.** My settings > Appearance has StudioHub's
  Appearance choices: light, dark or match my device; the light and
  dark backgrounds; an accent colour (twelve, your own, or Inbox's blue); text size; and which side
  buttons sit. Each choice shows straight away and is kept for the person, so it follows them to
  another browser once they sign in. Behind StudioHub, the hub's Appearance does this as before.

## 0.38.0 (22 Dec 2026)

- **A new sign-in page,** in the business's look: its logo at the top, a card in the middle, and
  Terms, Privacy policy and the version underneath. Two steps, as a measure against bots: the
  user name and Continue, then the password and Sign in. The server only takes the password with
  the first step's token, and not sooner than a person could type it. A user name alone works for
  addresses on the primary domain ("ruby" for ruby@wickedmail.email).
- **Keep me signed in.** On: 30 days. Off: until the browser closes, or 12 hours without use.
- **Terms and Privacy policy links,** set in Settings > Branding.
- **A logo for dark backgrounds** in Settings > Branding, for the sign-in page in dark mode.
- **A website at the email domain.** When Inbox is on a subdomain (inbox.wickedmail.email), the
  installer also gives the domain itself (wickedmail.email, and www.) its address and certificate,
  if it points at the server. Inbox shows a simple page there, with a link to sign in, and Terms
  and Privacy policy pages, until you put your own site's files in `data/website`.
  `--no-website` leaves the domain alone.

## 0.37.0 (22 Dec 2026)

Inbox on its own now does what StudioHub does for it.

- **Invitations.** Add a person by their current email address: they get an invitation to choose
  their own password, then sign in with their new Inbox address. If sending isn't set up yet, you
  get the link to pass on. People still waiting show as Invited, with Send again.
- **Forgotten your password?** on the sign-in screen emails a link to choose a new one, to the
  person's recovery address outside Inbox (My settings > Sign-in).
- **Two-step sign-in and passkeys.** My settings > Sign-in: an authenticator app, passkeys and
  recovery codes, and changing your password. Passkeys can sign in on their own. Owners can turn
  off someone's two-step sign-in if they've lost their phone and codes.
- **Branding.** Settings > Branding: the logo, accent colour, footer and address in Inbox's emails
  (invitations, resets, notices), with a preview. Light accents now get dark words on their buttons.
- Behind StudioHub nothing changes: these are StudioHub's.

## 0.36.0 (22 Dec 2026)

- **A status bar along the bottom.** It marks where Inbox ends, so you can see nothing is hidden
  below. On the left it shows whether you're connected, then what the screen holds: the open
  folder's messages and unread count in Mail, or whether My Vault is locked. On the right it shows
  storage used (mail and files together) and Inbox's version. On phones the tools already sit
  along the bottom, so the status bar is hidden there.
- **Stalwart 1.3.2.** The mail server moves up from 1.3.1, a patch release. Stalwart has removed
  1.3.1's downloads, so new Inbox images couldn't be built without this.

## 0.35.0 (21 Dec 2026)

- **A strict Content Security Policy.** Inbox's pages now tell the browser to run only Inbox's own
  scripts: anything else slipped into a page, by whatever means, wouldn't run. This matters most for
  My Vault, which while unlocked lives in the page's memory. Emails still show as before (their
  pictures and styles, in a frame that runs no scripts at all), and the one-off My Vault export page
  has a stricter policy of its own.

## 0.34.0 (21 Dec 2026)

**My Vault: your own passwords, in Inbox.** (Vault-Design.md, in the passwords repo)

- **My Vault on the toolbar**, for everyone with a mailbox: logins, bank accounts, cards, secure
  notes, and Wi-Fi and devices. Search, copy, a strong-password maker, and the notes on any item can
  be kept locked too.
- **Only the person can open it.** Passwords, PINs, card numbers and other secrets are locked in
  the person's own browser with their **My Vault passphrase** (Argon2id and AES-256-GCM) before
  Inbox sees them; Inbox then seals everything again with its own key. Owners have no settings for
  it and no way in. Names, websites, usernames and published details like bank account numbers
  show without the passphrase; secrets need it.
- **Locks itself** after 15 minutes without use, and when the tab closes.
- **A recovery code**, shown once when it's set up, is the only way back in if the passphrase is
  forgotten. Without either, the person can only start again with an empty vault.
- **Import** from the CSV that Chrome, Edge, Safari, Firefox, Bitwarden, 1Password and others
  export, and **export** to CSV (Bitwarden's format, which other password managers import).
- **Kept as long as the mailbox.** When someone leaves, their vault stays with their mail and goes
  when the mailbox is deleted. When the mailbox is set to be deleted, they're emailed a one-off
  link, at the outside address they were invited with (behind StudioHub), to a page where their
  passphrase opens their passwords on their own device and saves them. The link works once, until
  the mailbox goes. On its own, Inbox has no outside address for people, so they export before
  they leave.

## 0.33.0 (21 Dec 2026)

- **The Passwords button is gone from the toolbar.** The separate Passwords app it opened has been
  withdrawn from StudioHub's catalog: a password manager for Studio Apps will be built from scratch.

## 0.32.0 (21 Dec 2026)

- **A Passwords button on the toolbar**, for people who have the new Passwords app in StudioHub.
  It opens Passwords, and has a dot until the person has set up their vault. Inbox only asks
  Passwords whether the vault is set up: it never sees any passwords, which only the person's own
  device can read. Without the Passwords app there's no button.

## 0.31.0 (21 Dec 2026)

- **Passwords is taken out of Inbox.** The Passwords screen, its settings and the bundled
  Vaultwarden are gone, and so are the `/passwords/` addresses the Bitwarden apps used. Vaults
  already created stay in the data folder untouched, and are still backed up and restored, so
  nothing anyone saved is lost.
- **The mail server starts without waiting on GitHub.** A new Stalwart fetched files from GitHub
  as it first started, and waited for them: when GitHub was slow, a new install's mail server
  (and Inbox's own test runs) sat for minutes, or never started. Now:
  - its own web interface, which Inbox never uses, is off and read from an empty file here;
  - the spam filter's rules come from a pinned copy in the image (spam-filter v3.0.8, checked by
    its SHA-256), the same rules as before, rather than the latest from GitHub;
  - the very first start, before those settings are in, can't reach outside at all, so anything
    it tries to fetch fails at once instead of waiting;
  - the IP-location lists used for spam scoring still download, in the background.
  A new mail server with GitHub completely stalled now starts in a few seconds (it never did).
- **Inbox's tests no longer stall on GitHub's machines.** There Stalwart's check of the DNS
  resolver waited about 15 seconds at every start and settings change; the tests now set it to
  give up quickly, and when set-up does miss its deadline they say why.

## 0.30.0 (21 Dec 2026)

**Passwords: sign in with Inbox.** (docs/Passwords-Sign-in-Design.md)

- **The vault is inside Inbox.** Passwords now shows the vault itself, signed in with Inbox:
  no second account to make, no confirmation email, no address to type. The first time, people
  choose a master password; after that they type it to unlock. Apps and two-step sign-in are in
  a window beside it, and the vault can still be opened in its own tab.
- **The Bitwarden apps sign in with Inbox too:** enter your Inbox address and choose Use single
  sign-on. Apps already signed in with email and master password carry on as they are.
- **Vaults made before are kept.** The first time someone signs in with Inbox, their existing
  vault is linked to them by their address, and opens with the same master password.
- **New vaults only through Inbox.** The vault's own Create account is gone, so a vault can only
  be made by someone Passwords is on for, signed in to Inbox.
- How: Inbox is the OpenID Connect sign-in provider for its own Vaultwarden (1.37.5 already
  includes single sign-on). Vaultwarden reaches Inbox inside the container; each vault has its
  own client secret and signing key, kept in Inbox's folder for the account.

## 0.29.1 (21 Dec 2026)

- **Message windows stay in place at any screen size.** When the app is scaled to fit the
  screen (or Text size is set in StudioHub), new-message, reading and Contacts windows were
  placed in the wrong pixels: short of the mail area on smaller screens, and past it on larger
  ones, with Send and the close button off screen. They also now follow the mail area when the
  screen underneath changes, and on a phone they end at the bottom of the screen.

## 0.29.0 (20 Dec 2026)

- **Inbox's notices are in the business's look**, like the rest of Studio Apps' email: the
  logo (or the business's name), the accent colour along the top, and the email footer, name
  and address from StudioHub's Business > Branding and Profile. "Your mailbox is nearly full"
  and "… will be deleted" now arrive this way, with the plain text kept for mail apps that want it.
- Inbox now takes **Branding** from StudioHub's shared settings (with StudioHub 0.24.0).

## 0.28.0 (20 Dec 2026)

- **Contacts opens in a narrow window**, where a new message opens, over whatever you're doing.
  It's one column: search, New, and the contacts by name; click one to change it, write to it
  or delete it. Write opens the new message on top. With a team's contacts too, a list at the
  top chooses whose.
- **Settings shows only for Owners.** Other people no longer see it, greyed out, in the top bar.
- **My settings → Addresses** shows for people an Owner lets add their own addresses or domains.
  They can now **change** an address they added as well as add and remove it; if the new one
  can't be had, the old one stays.

## 0.27.0 (20 Dec 2026)

**Choose the address when you invite someone, and let them add their own.** Needs StudioHub
with invite options (the Add someone box asks Inbox for its fields).

- **Add someone** in StudioHub, with Inbox ticked, asks for the person's mailbox address (and its
  domain) and how many domains and addresses they can add. The invite still goes to the email
  they gave, which can be anywhere. Inbox checks the address there and then and keeps it for
  them for 30 days, so nobody else can take it before they accept.
- **My settings → Addresses**: people add addresses to their own mailbox, on the business's
  domains or on domains of their own, and add those domains (with the DNS records to set up),
  up to the limits an Owner gives them. They can remove what they added.
- **Settings → Mailboxes**: an Owner sets "Domains they can add" and "Addresses they can add" for
  each person (0: none, the default). The Domains list shows whose a domain is.

## 0.26.1 (20 Dec 2026)

- **Passwords works behind StudioHub.** Opening Passwords answered "Something went wrong" (500)
  for every account: Inbox kept each account's Vaultwarden ports in the hub's own top-level data
  folder, where it isn't allowed to write. They're kept in Inbox's own folder (`_apps/inbox/`).

## 0.26.0 (20 Dec 2026)

**A name for each address.** Someone with addresses on more than one domain can show a different
name on each, such as their own on one and a business name on another.

- **My settings → Names** lists every address you can send From, with the name people see. Click
  one to change it; the window shows how mail will look. **Use …** goes back to the usual name
  (your own, or a shared mailbox's).
- Writing: the From list shows each address with its own name, and mail goes out with it. The
  mail server's sending identity follows, so Sent and phones that use it agree.
- A shared mailbox's names are changed by an Owner.

## 0.25.0 (19 Dec 2026)

**Contacts**, on the toolbar under Mail (design: docs/Contacts-Design.md).

- An address book for each mailbox: **My contacts**, and each team's, shared by everyone in it.
  Search by name or address; change a contact's name or address, write to them, or delete them.
- **+ New contact**: a name and an email address.
- **+ Contact** beside any address in a message that isn't a contact yet adds it in one press,
  with its name.
- **Writing**: To, Cc and Bcc suggest contacts as you type.
- Kept by the mail server, so the same contacts are on phones and computers set up with the
  account (CardDAV); the iPhone set-up profile now adds contacts too.

**Icons everywhere**: every emoji is now a matching line icon (folders, files, buttons, the
toolbar, note and calendar marks, the shared-link page), all the same style and size and in one
colour: the highlight colour chosen in Appearance. Plain buttons show their words in it too; the
toolbar's words are smaller.

## 0.24.0 (19 Dec 2026)

**More than one domain** (design: docs/Domains-Design.md).

- **Settings › Domains**: add other domains beside the primary one. Every domain's mail comes in
  through the same mail server, `mail.<primary domain>`; each shows the DNS records it needs
  (MX and SRV records), checked and, with a Cloudflare token, added by Inbox.
- **Addresses on any domain**: a person's or shared mailbox's address, and its other addresses,
  can be on any of the domains, so jane@ on two domains both arrive in Jane's mailbox. The same
  name can be two different people on two domains. Adding a person or shared mailbox has a
  domain list beside the address.
- **Choose the From address** on each message: the mailbox's own address or any of its others.
  A reply starts From the address the message was sent to.
- **Catch-all**, per domain: mail to an address nobody has goes to a mailbox you choose (off,
  returned to the sender, by default).
- **The primary domain** is where new people get their address. On its own, Inbox can make
  another domain the primary. **Under StudioHub it's the hub's**, from its Business settings
  (`profile.domain`, or the domain of the sending From address), and locked in Inbox; every
  other Studio app uses only that one.
- A domain can be removed once no address uses it. The first owner gets `postmaster@` and
  `abuse@` on every domain, as mail servers are expected to have.
- Passwords: people can make a vault with an address on any of the domains.
- Upgrading moves an install's domain into the new list as its primary (migration 005).

## 0.23.0 (19 Dec 2026)

Passwords: when someone goes.

- **A leaver's vault is switched off at once**: when their mailbox is switched off, they're
  deleted (their mail forwarding), or the owner takes them off Passwords, they're signed out of
  every app and can't sign in. Put back, it's on again, with everything still in it.
- Inbox does this through Vaultwarden's admin pages, which answer only Inbox, on 127.0.0.1, with
  a key only Inbox holds (Vaultwarden is given only its Argon2id hash). They're never reachable
  from outside, however the address is spelled.

## 0.22.0 (19 Dec 2026)

**Passwords**, on the toolbar (design: docs/Notes-and-Passwords-Design.md §2).

- A password vault for each person, used with **Bitwarden's** official apps and browser
  extensions, which fill in passwords on websites and in apps, on phones and computers. Kept by
  **Vaultwarden** (1.37.5, unmodified), which Inbox now runs beside the mail server, at
  `<Inbox's address>/passwords`.
- **Zero knowledge**: everything in a vault is encrypted on the person's own device with a key
  made from their master password, which never leaves it. The server only holds scrambled data;
  nobody else can read a vault, not the owner, not whoever runs the server.
- **Only people with a mailbox here** can make a vault: sign-up is limited to the business's
  domain and confirmed by an email that only reaches mailboxes here (Vaultwarden's mail goes to
  Inbox, which puts it straight into the person's mailbox and sends nothing anywhere else).
- Locked down: no admin pages; no inviting outside addresses; no changing a vault's email
  address; no password hints; website icons are never fetched by the server; sign-in attempts
  are limited by the visitor's real address.
- **Settings › Passwords** (owners): turn it on, for everyone or the people chosen.
- **Passwords** on the toolbar: make your vault, turn on two-step sign-in (and Argon2id), and get
  the apps, with the server address to type in.
- Vaults are in Inbox's encrypted backups.

## 0.21.0 (19 Dec 2026)

**Locked notes.**

- **🔒 Lock** a note with your mail passphrase (from My settings › Privacy). Its words, pictures
  and files are encrypted in your browser with your own key, so nobody else can read them: not
  the owner, not whoever runs the server. Only its title stays readable, in the list and in
  Apple Notes.
- Opening a locked note asks for the passphrase once per visit; it saves as you type, locked.
- **🔓 Remove lock** makes it an ordinary note again.
- Without a mail passphrase yet, Lock says where to set one up.

## 0.20.0 (19 Dec 2026)

Notes, more.

- **Pictures** in a note: 🖼 Picture, or paste or drop one in. They're kept as part of the note,
  so Apple Notes shows them too.
- **Attach files** to a note (📎 Attach); they're listed under it, to download or remove.
- **Drag a note onto a folder** on the left to move it there.
- **✎ Note** in the bar at the top starts a new note from anywhere in Inbox.
- **Team notes**: a team's shared mailbox has notes of its own, listed under the team's name on
  the left, for everyone in the team.
- Notes are stored the way Inbox stores drafts, then encrypted by Inbox when *Only I can read my
  mail* is on; an encrypted note's pictures and files come back with it when it's saved again.

## 0.19.0 (19 Dec 2026)

**Notes**, like Apple Notes, on the toolbar (design: docs/Notes-and-Passwords-Design.md §1).

- Folders on the left (All notes, Notes and the folders you make inside it, Recently deleted); the
  notes in the middle, pinned first then newest edit first; the open note on the right.
- The first line is the note's title. Title, Heading and Body; bold, italic, underline,
  strikethrough; checklists (tick an item by clicking its circle), bulleted and numbered lists,
  quotes. It saves as you type.
- Pin a note to the top, move it to another folder, delete it (to Recently deleted, where you can
  put it back or delete it for good). Search finds the words inside notes.
- Kept in your mailbox's Notes folder, in the form Apple uses for notes in a mail account, so they
  also show in **Apple Notes** on an iPhone, iPad or Mac set up with your Inbox account. Mail
  doesn't list notes.
- With *Only I can read my mail* on, notes are encrypted too and open here with your mail
  passphrase (Apple Notes can't open those).
- On a phone, the list and the note take turns, with a back button.

## 0.18.0 (19 Dec 2026)

Sharing in Files works like Google Drive.

- **Share…** on any file or folder of your own: in the folder's header, in a file's box, or with
  one thing ticked. Add people by name or email, each as a **Viewer**, or for a folder an
  **Editor** (who can add, change and delete things in it). Change or remove anyone's access in
  the list.
- **General access: Restricted or Anyone with the link.** With the link, anyone can open the file
  or folder and download it without signing in: a file shows its name, size and a picture's
  preview; a folder shows what's in it, its folders to open, and **Download all** as a zip. Only
  what you shared can be reached through the link. Set it back to Restricted and the link stops
  working. **Copy link** puts it on the clipboard.
- A single file shared with someone appears in their **Shared with me** (the mail server shares
  folders, so Inbox looks after single files itself), to view and download.
- Things you've shared show 👥 (people) and 🔗 (link) in the list. Deleting something turns off
  its link and its sharing.
- **The name in the top left**: the envelope now sits to the left of *Inbox*, at the size of the
  letters.
- **My settings > Privacy** uses the full width of its panel, and **Turn on encryption** sits on
  the right.

## 0.17.0 (19 Dec 2026)

- **My settings > Privacy** reads better. The points under *Only I can read my mail* were
  scattered across the line (each bold word pulled into its own column); they're now a plain
  numbered "How it works" and a "Good to know" list, in simpler words.
- When it's on, the page shows **On** and since when, then three parts: *Older mail*, *Your key
  and passphrase*, and *Turn it off*, each saying what happens.
- The turn-on steps say "Step 1 of 2" and "Step 2 of 2", and the change-passphrase box says
  plainly how to use the recovery file instead.

## 0.16.0 (19 Dec 2026)

Mail's windows work like ProtonMail's.

- Reading and writing open in **windows docked to the bottom right** of the mail area, each half
  its width, instead of a pop-up in the middle. The first takes the right half, the next opens
  beside it on the left, and more open over the top of those, a little up and to the left.
- The list stays usable behind them: open another message, change folder or search while a
  message or a reply is open. Click a window to bring it to the front; opening a message that's
  already open brings its window forward.
- **Make it as big as the mail area** (the button by ×) and back again, in each window.
- Reply, Reply all and Forward open beside the message instead of closing it.
- The window's title is the message's subject (or what you've typed as the subject).
- Esc closes the window at the front. On a phone, a window fills the mail area.

## 0.15.0 (19 Dec 2026)

The mail server is now Stalwart 1.3.1 (it was 0.16.27).

- **Search inside files.** Searching Files finds the words inside documents too (PDF, Word and
  other Office files, OpenDocument, EPUB, RTF and text), not just in names. The mail server reads
  each file a moment after it arrives.
- **Upgrading moves the mail server's data by itself.** Stalwart 1.x keeps its data in a new
  layout, so the first time Inbox 0.15 starts on an install from before, it uses Stalwart's own
  tool (stalwart-migrate 1.1.0, bundled) to copy everything (mail, calendars, contacts, files,
  settings) into the new layout and check the copy, with the mail server stopped for that time
  (half a minute on a small install; mail sent meanwhile is retried by the sending server). It
  needs free disk space for a second copy of the mail, and says so if there isn't any.
- The old data is kept, untouched, beside the new (`data-0.16`). To go back, put it back as `data`
  and run Inbox 0.14. Once mail works, `inbox upgrade-mail-server --remove-old` frees the space;
  `inbox upgrade-mail-server` alone says where things stand.
- Mailboxes where *only I can read my mail* is on stay encrypted; Inbox puts their settings back
  exactly as before on the first start.
- Phones' calendar, contacts and Files apps fetch everything once more after the upgrade.
- A backup made before 0.15 still restores: its data is moved to the new layout on the next start.
- Sharing and inviting still list everyone with a mailbox here: Stalwart 1.x hides that list
  unless asked, so Inbox asks.

## 0.14.0 (19 Dec 2026)

- **Settings > Files: the biggest file.** The owner chooses the largest single file anyone can
  upload, from 1 MB to 5,000 MB (it was fixed at 50 MB). It applies everywhere a file comes in:
  Files, Save to Files, and Finder or File Explorer. Each person's storage allowance still applies.
  On hosting where several businesses share one mail server, it's shown but not changed there.
- Files are now 50 MB as the page said: the mail server's own file store stopped at 25 MiB.
- Big files go through without being held in memory: uploads wait on disk and stream to the mail
  server, and downloads stream back.
- Email attachments are separate and stay at 25 MB, what most mail providers take.

## 0.13.0 (18 Dec 2026)

Only I can read my mail (design §8.2).

- **My settings > Privacy > Turn on**: choose a mail passphrase (separate from your sign-in
  password), keep the recovery file it gives you, and from then on your mail is encrypted with a
  key only you hold. Not the owner, not whoever runs the server, not anyone who copies it can read
  it.
- The key is made in your browser (OpenPGP, Curve25519). Inbox keeps it locked with your
  passphrase, which it never sees, so any computer you sign in on can open your mail.
- New mail is encrypted by the mail server as it arrives; Inbox encrypts what it stores itself:
  the copy of what you send, and your drafts. **Encrypt my existing mail** does the mail already
  there, in the background.
- Opening an encrypted message asks for the passphrase once per visit, then decrypts it in your
  browser, pictures and attachments included. Reply, forward and drafts work as before.
- **Download my key** (locked) for Thunderbird, or FairEmail with OpenKeychain. **Change
  passphrase**, from the old one or from the recovery file. **Turn off**: new mail is readable
  again; what's encrypted stays so and still opens.
- Subjects, senders and dates stay readable, so lists, search by them, rules, the spam filter and
  out-of-office still work. Shared mailboxes can't use it.
- The web app loads the encryption code only when it's needed.

## 0.12.0 (18 Dec 2026)

Encrypted at rest (design §8.1).

- **Backups are encrypted**: each daily backup is one file, `inbox-<time>.tar.gz.age`, that shows
  nothing without a key. This server opens its own; the **recovery key** opens them anywhere.
  Settings > Backups: download it once, keep it somewhere safe (a password manager is ideal), and
  say so; Inbox then forgets it. Lost it? Make a new one there.
- **Restoring on a new server**: `inbox restore FILE --key recovery-key.txt`. Older, unencrypted
  backups still restore.
- **Every app's data on an encrypted volume**: a new server is set up encrypted by the installer
  (studio-edge 0.2.1, LUKS2, opened at boot before Docker; `--no-encrypt` to skip). On a server
  that already has data, `inbox encrypt` moves it across (the apps stop for a few minutes), and
  `inbox encrypt finish` deletes the old copy once all's well (`inbox encrypt undo` puts it back).
- Behind StudioHub, backups and their recovery key are StudioHub's (0.22).

## 0.11.0 (18 Dec 2026)

Together (design §6).

- **Bookings on your calendar** (behind StudioHub, with Bookings 0.32): each appointment you take
  and each class you teach is in a calendar called *From Bookings*, kept up to date by Bookings as
  things are booked, moved and cancelled. It's read-only here: change them in Bookings.
- **Busy in Inbox, busy in Bookings**: Bookings reads when you're busy in your own calendars
  (times only, never what or where), so customers can't book over your dentist's appointment.
  Events marked free, ones you've declined and Bookings' own don't count.
- **Phones get the calendars too**: the iPhone profile now adds your calendars to Calendar as well
  as your mail; the set-up page shows the calendar (CalDAV) address for Android (with DAVx⁵) and
  other phones.
- **Demo**: Swan River Yoga's team meeting is in hello@'s calendar every Monday, with a few
  events of Priya's and Jordan's own, and hello@'s files have the timetable, pose sheets,
  policies and marketing ideas.
- For StudioHub: Inbox answers `calendar.put`, `calendar.remove` and `calendar.busy` for Bookings.

## 0.10.0 (18 Dec 2026)

Files everywhere (design §5).

- **Save to Files**: under a message, each attachment has *Save to Files*; choose the folder (yours,
  a team's, or one shared with you that you may change). A name already there asks *Replace it* or
  *Keep both*.
- **Attach from Files**: *🗂 From Files* beside 📎 Attach when writing; tick the files to attach.
- **Email it**: in a file's pop-up, or *Email* with several files ticked, opens a new message with
  them attached.
- **Share a folder**: in your own files, open a folder and press *Share…*. Each person can *see*
  it, or *change* it too; it shows under their Files with your name. Team files (each shared
  mailbox's) are shared with its members already.
- **On a computer**: Files opens in Finder (Go, then Connect to Server) or File Explorer (Map
  network drive) at `https://mail.<your domain>/dav/file/<your address>/`, signed in with your
  address and a password made with *Add a phone*. My settings › Phones and apps shows the address,
  and the calendar address (CalDAV) for phones' own calendar apps. Inbox passes these through to
  the mail server; it keeps nothing.
- **Sort** a folder by name, size or when it changed (click the heading).
- **Drop onto a folder** in the list to upload straight into it.
- Search still finds files **by name**: the mail server (0.16) doesn't yet look inside files. It
  comes with the mail server upgrade (0.15).

## 0.9.0 (18 Dec 2026)

Files (design §5).

- **Files** joins Mail and Calendar on the toolbar down the right.
- **On the left**, the folder tree: *My files*, then each team's files (every shared mailbox has
  a files space of its own, for its members), then anything shared with you. ▸ opens a folder's
  folders; the folder you're in is highlighted, with the tree open down to it. *Upload* and
  *+ New folder* at the top; at the bottom, how much of your storage is used (mail and files share
  it).
- **In the middle**, the folder you're in, with where it is across the top: its folders first,
  then its files, at every level, with each one's size and when it changed. A page at a time,
  sized to the window, so nothing scrolls.
- **Drop files anywhere in the middle** to upload them to that folder; drop a whole folder and
  its own folders come too. Each upload shows its progress. A name that's already there asks:
  *Replace it*, *Keep both* (the new one gets a number) or *Skip it*. One file can be up to 50 MB.
- **Click a file** to see it in a pop-up: pictures, PDFs and plain text are shown, anything else
  can be downloaded. *Download*, *Rename*, *Move…* and *Delete…* (there's no bin).
- **Tick several** to move them, download them (as a zip, folders and all) or delete them.
- **Search** finds files and folders by name anywhere in the space you're in, and says where they
  are.
- Files are the mail server's own (JMAP for File Storage), so they're in the backups with the
  mail.

## 0.8.0 (18 Dec 2026)

Calendars with people (design §4).

- **Invite people.** *People* on an event: names come up as you type for everyone with a mailbox
  here; anyone else by their email address (up to 20 in all). Saving sends the invitations:
  people here find it in their calendar at once, waiting for an answer; others get an
  invitation by email, through your provider, that any calendar app understands. Changing or
  deleting it later tells them too (*Cancel the event*).
- **Who's free.** Beside the people here, that day's busy times across the working day (only
  the times, never what), and **Find a time**: the next slot as long as this one, on a weekday in
  working hours, that suits everyone here.
- **Answering.** An invitation shows who sent it and who's going (✓ going, ? maybe, ✕ not
  going), with *Going? Yes / Maybe / No*. The organiser hears at once; someone outside gets the
  answer by email. Deleting someone else's invitation says no first. Only the organiser can
  change or move an event with people in it.
- **Invitations in mail.** A message with an invitation (or an answer to one, or a cancellation)
  shows it as a card at the top: what, when and where, and *Yes / Maybe / No*. An invitation
  from outside goes into your calendar when you answer it.
- **Team calendars.** Each shared mailbox (info@, classes@ …) has a calendar of its own, which
  its members see under *Teams* and can add to; invitations from it come from the team's address.
  People added to or taken off a shared mailbox gain or lose its calendar with it.
- **Sharing.** ⋯ on one of your calendars: share it with anyone here, to see it or to change it
  too. Calendars shared with you are under *Shared with me*, marked read-only when they are.
- Calendar and event ids now say whose calendar they're in (`<account>.<id>`).

## 0.7.0 (18 Dec 2026)

Calendar, and a toolbar down the right (design: docs/Calendar-and-Files-Design.md §2, §4).
Includes iteration 0.6.0 (the toolbar), which wasn't released on its own.

- **Mail and Calendar** (and soon Files) are buttons on a toolbar down the right-hand side, the Mail button
  showing how much new mail there is. Each remembers where you left it. On a phone they're a bar
  along the bottom. (Files joins them in 0.9.) The How to panel has gone, and Mail is no longer in the bar
  across the top.
- **Calendar.** Your calendars on the left, ticked to show or hide, each in its own colour (⋯ to
  rename, recolour or delete; *+ New calendar*), with a small month to jump to any day. In the
  middle, **Day**, **Week** (the standard) or **Month**, with *Today* and ‹ › to move.
  - Week and Day show the hours, with the working day filling the window and the rest of the day
    a scroll away, shaded; a red line shows the time now. Events side by side when they overlap.
  - **Click an empty time** for a new event there, or drag down over the times it takes.
  - **Drag an event** to move it, to another time or day; drag its bottom edge to make it longer or
    shorter. (One occurrence of a repeating event at a time.)
  - **Click an event** to see it in a pop-up: when, where, the video link, repeats, reminders and
    notes, with **Edit** and **Delete**. A repeating event asks: this one, or all of them.
  - **New and edited events**: title, calendar, all day or start and end, repeats (every day,
    week on chosen days, month or year, every so many, until a date or so many times), where, a
    video link, a reminder (by email, so it comes with Inbox closed) and notes.
  - Month shows as many events in each day as fit, then *+ more*, which opens the day.
- **My settings › Calendar**: which day weeks start on, the working day's hours, and the reminder
  new events get. Kept for the browser.
- The calendars are the mail server's own (JMAP for Calendars), so they're in backups and, with
  0.11, on phones too.
- Uses @studioapps/ui 0.8.0 (ToolRail).

## 0.5.1 (18 Dec 2026)

- **A message and a new message open without flickering.** Each pop-up now gets everything it
  needs first (the message; or the To, subject, signature and quoted text) and opens complete,
  instead of opening empty and filling in.
- Going to the next or previous message keeps the one showing until the next has loaded, and
  Show pictures no longer empties the pop-up; the buttons wait until it's there.
- The message's frame starts in the message's own background colour, so it doesn't flash white
  (or dark) while it draws.

## 0.5.0 (18 Dec 2026)

- **Fits the screen it's on**, as AstrologyStudio does: Inbox scales itself to the window, a
  little smaller on a small laptop (down to 80%) and larger on a big screen (up to 140%), so a
  screen shows in full with nothing cut off and no empty space around it. It follows the window as
  you resize it. Phones keep their own size, and printing is always at 100%.
- **Text size**, in StudioHub's Appearance: Fit to screen (the standard), or a set 90%, 100%, 115%
  or 130%, for that device. Inbox follows it.
- Uses @studioapps/ui 0.7.0.

## 0.4.1 (12 Dec 2026)

- **The demo's mail domain works on a real server.** The mail server refuses reserved names such
  as `swanriveryoga.example`, so the sample business's domain now goes under the server's own
  address instead (`swanriveryoga.studioapps.org`), and a load that failed on the reserved name
  isn't stuck with it.

## 0.4.0 (12 Dec 2026)

- **StudioHub's Demo module can load its sample business into Inbox.** StudioHub's signed
  `GET /_studio/accounts/{a}/demo` says whether the account is empty (no shared mailboxes and no
  mail), and `POST …/demo/load` sets the sample's email domain (unless one is chosen already),
  gives the staff their mailboxes, makes the shared hello@ for them and the owners, and places two
  months of mail straight into Inbox, Sent and Junk (read or unread, starred, answered, in
  conversations). Nothing is sent. The manifest says `"demo": {"format": 1}`.

## 0.3.0 (11 Dec 2026)

- **Choosing another folder works every time.** After the first folder you chose, clicking
  another one did nothing until the page was reloaded: the app only redrew when the page's path
  changed, and choosing a folder changes only the `?folder=` part of the address. It now redraws
  for either (this also affects any other screen whose address differs only after the `?`).
- **Folders inside folders.** New folder has an *Inside* choice (for example Inbox, so you get
  Inbox › Archive), and ⋯ beside a folder renames it or moves it inside another, or back to the
  top. Folders are listed as a tree, indented under the one they're in, and the Move to list
  shows the whole path. A folder can't go inside itself, names can't have "/" in them, and a
  folder with folders inside it can't be deleted until they're moved or deleted.
- **Rules can file into any folder, including ones inside others.** My settings > Rules now
  chooses the folder from a list (Inbox › Archive is filed by its path, `Inbox/Archive`), or
  *A new folder…* to type a name that's made when mail first goes there.
- **Labels.** Make labels with a name and colour under Labels on the left (+ New label; ⋯ to
  rename, recolour or delete). Put them on ticked messages with *Label…*, or in an open message
  with *+ Label* (and × to take one off). A message can have any number, and keeps them when it's
  moved. Click a label to see all its mail, from every folder, or choose it beside Search to
  look for words in it. Rules can label mail as it arrives (*Label it*). A shared mailbox's
  labels are shared by everyone in it. Labels are kept as message keywords in the mail server,
  so phones see them as IMAP flags. Deleting a label takes it off every message; the messages stay.

## 0.2.0 (10 Dec 2026)

- **Pictures in messages.** Press Picture, or paste or drop one in. Click a picture to make it
  small, medium, large or full width, link it, or remove it. Pictures are scaled down in the
  browser (photos to 1600 pixels wide) and go inside the message as inline parts
  (multipart/related, `cid:`), so they show in every mail app without "load remote pictures".
  Pictures in a draft opened again, or quoted in a reply or forward, go with it too. Up to 30
  pictures and 10 MB in a message's text.
- **A signature with your logo and links.** My settings > Signature has the same editor: words,
  links, and pictures (kept small, 800 pixels at most). It's cleaned when saved: no scripts, and
  links only to web, mail and phone addresses.

## 0.1.3 (10 Dec 2026)

- **Saving a draft or sending to an address typed on its own** (`ada@acme.com`, no name) failed
  with "Input should be a valid string": the app sends no name as null, which the server
  refused. It's now taken as no name.

## 0.1.2 (10 Dec 2026)

- **Starts behind StudioHub on a server.** The mail server's files, the secrets and backups now
  live in `<data>/_apps/inbox/` behind the hub. Before, Inbox put them at the top of the data
  folder, which is the hub's: on a server, where each app runs as a user of its own, it couldn't
  write there, the mail server never started and the hub removed it as unhealthy. On its own
  install nothing moves.

## 0.1.1 (10 Dec 2026)

- **Installable from StudioHub**: behind the hub, Let's Encrypt's checks and mail apps'
  set-up requests (`/.well-known/`, `/mail/config-v1.1.xml`, `/autodiscover/`), which the hub's
  Caddy sends from mail.<domain>, autoconfig.<domain> and autodiscover.<domain>, now reach Inbox
  without an account. Before, they were refused with "Open Inbox from StudioHub". Needs
  StudioHub 0.9.10, which publishes Inbox's mail ports and routes those names.

## 0.1.0 (10 Dec 2026)

The first version: everything in the v1 design (docs/Inbox-design.md).

- **The mail server**: Stalwart 0.16.27, unmodified, in Inbox's own container. Inbox starts it,
  sets it up (its listeners on ports above 1024, its rules told about them, logs, spam
  filter), restarts it if it stops, and stops it for the seconds a backup takes. Data in
  RocksDB, Stalwart's recommended store for one server.
- **Mailboxes**: one per person, made as they're added (firstname@, with a fallback when
  that's taken); 5 GB each by default; renaming keeps the old address as an alias;
  shared mailboxes (info@) with members who can read and send as them; aliases;
  postmaster@ and abuse@ for the first owner.
- **Leavers**: their phones stop at once, new mail is forwarded for 90 days, the owner is
  reminded a week before, then the mailbox is deleted. Export a copy (.zip of .mbox) first.
- **Mail**: folders, a page of messages at a time, the message in a pop-up (HTML cleaned,
  pictures from other sites held back, shown in a sandboxed frame), reply, reply all,
  forward, drafts, attachments, stars, read/unread, move, junk and not junk, delete and
  empty, search, live updates.
- **Sending** only through your provider's SMTP server, routed by sender domain; mail from a
  domain with no provider isn't sent straight out.
- **My settings**: signature, out-of-office (with dates) and rules, as one Sieve script.
- **Phones**: an app password per device, a QR code that opens the settings on the phone, the
  iPhone/Mac profile, autoconfig and autodiscover.
- **Owners**: domain, sending, mailbox defaults, DNS records checked (and added through
  Cloudflare), the mail server's certificate (Let's Encrypt), activity.
- **StudioHub**: people the hub adds get mailboxes; taken away, they're switched off; sending
  comes from the hub's Business settings; one mail server serves every account's domain.
  See docs/StudioHub-changes.md for what the hub needs to publish Inbox's mail ports.
- **Installer** and the `inbox` command: status, logs (mail too), update, backup, restore.
