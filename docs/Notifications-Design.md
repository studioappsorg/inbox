# Inbox: notifications — design

*31 Dec 2026. Built in 0.47.0, for Inbox on its own. New mail and calendar reminders show as
notifications on a phone or computer, even when Inbox is closed.*

---

## 1. Decisions

| Question | Decided |
| --- | --- |
| What a notification shows | **Sender and subject**, as phone mail apps do. Each person can switch a device to just "New email". |
| "Only I can read my mail" is on | **Always just "New email"**, with no choice. |
| Which mail | **New mail in the Inbox folder**, the person's own mailbox. Never Junk, nor mail a rule files elsewhere. |
| Shared mailboxes (info@) | **Off**, with a switch for each one. |
| Calendar reminders | **Yes, with new mail**, on by default. From the person's own and their teams' calendars, not ones others share with them. |
| Reminders by email | They carry on. A device told about calendars isn't also told about that email. |
| Behind StudioHub | **Not yet.** The tab doesn't show there, and nothing runs. |
| Quiet hours | **None.** Phones and computers have their own (Focus, Do Not Disturb). |

## 2. What it looks like

**My settings › Notifications**:

- **Turn on notifications** on this device. The browser then asks its own question.
- On an iPhone or iPad where Inbox isn't on the Home Screen yet, the steps to add it come first.
  There, notifications only work from the Home Screen app.
- If they were refused earlier, it says so and where to change it. Inbox can't ask twice.
- Once on: new email, each shared mailbox, and calendar reminders, each with its own switch; **Show**
  (who and what about, or only that there's something new); **Send a test**; and **Turn off**.
- **Your other devices**: each with its name, since when, and **Turn off** (for a lost phone).

Inbox never asks by itself on opening: people refuse, and that's hard to undo.

**The notification**

| | |
| --- | --- |
| One email | **Sam Lee** · Thursday's class |
| Several close together | **4 new emails** · Sam Lee, Priya N and others |
| Private | **New email** |
| Calendar | **Team catch-up** · 10:00 am · Studio 2 |

Tapping opens that email, or the Inbox folder when there are several. The app icon's badge shows the
unread count.

## 3. How it works

```
Mail arrives → Stalwart → Inbox (what's new? who wants it?) → Apple / Google / Mozilla / Microsoft → device
```

1. **The device subscribes.** The browser gives Inbox an address at its maker's push service, and a
   key only that device can open.
2. **Inbox listens to Stalwart.** It keeps one connection for each mailbox that has a device with
   notifications on, and none for the others.
3. **On each delivery** Inbox asks what's new since last time, keeps what's unread in the Inbox folder,
   waits 5 seconds for others to arrive with it, and sends one notification.
4. **It's encrypted for the device.** The push service passes it on without being able to read it.

**Reminders** are worked out for the next day or so, in the device's time zone, every hour and whenever the
calendar changes. One missed while Inbox restarts is still given, up to 10 minutes late, and never twice.

There's no account or fee: each install makes its own signing key.

### Checked against Stalwart 1.3.2 (the version Inbox bundles)

- A test email was announced on Stalwart's event stream (`EmailDelivery`) at the moment it was delivered.
- `Email/changes` then named exactly the new message.
- Stalwart can also send push notifications **by itself**, and it accepted a subscription with a folder
  filter and chosen fields. No notification was sent to a real device.

### Why not let Stalwart send them?

It would be less code, but:

- Stalwart's first message to each device is a confirmation code, not a notification. Apple requires
  every push to show something, and withdraws the subscription from apps that don't.
- Inbox couldn't choose the wording, group several emails, or set the badge.
- It can't carry calendar reminders worded our way, or anything from other Studio Apps.
- The standard behind it is still a draft; revision 04 came out in October 2026.

So **Stalwart says when mail arrives, and Inbox sends the notification**.

## 4. Privacy and security

- **Who can see what.** The push service sees that a device got something, and when. It can't see the
  contents. The lock screen shows whatever the person chose above.
- **Only known push services.** The address comes from the browser, so Inbox accepts only Apple's,
  Google's, Mozilla's and Microsoft's, over https. Otherwise someone could make the server call
  addresses of their choosing.
- **It stops when access stops.** Signing out removes that device. A new password, signing out
  everywhere, a mailbox switched off or a person removed clears all of theirs.
- **Kept encrypted** in the database, like the mailbox passwords.
- **The signing key must be in backups.** If it's lost, every device has to turn notifications on again.

## 5. Limits to know about

- **Delivery isn't guaranteed.** It's usually seconds, but battery saving can delay it and a push service
  can drop it. Mail itself is never affected.
- **iPhone and iPad:** iOS 16.4 or later, from the Home Screen only. There are reports of subscriptions
  ending without the person doing anything, so Inbox checks each time it's opened and renews quietly.
- **Computers:** the browser usually has to be running.
- **Read elsewhere:** a notification already showing stays until it's dismissed or Inbox is opened on that
  device, because Apple doesn't allow silent updates to remove it.
- **Two alerts:** someone who also uses their phone's own mail app will get both. The settings page says so.

## 6. What changes in the code

| Part | Change |
| --- | --- |
| `web/src/pwa/sw.js` | Show a notification; open the right email when tapped |
| `web/src/push.ts` (new) | Subscribe, unsubscribe, check on opening |
| `web/src/pages/Notifications.tsx` (new) | The Notifications tab |
| `server/…/push.py` (new) | Signing key, encrypting, sending, dropping devices that have gone |
| `server/…/watch.py` (new) | Listening to Stalwart, grouping, deciding who's told |
| `server/…/api/push.py` (new) | Add, change, remove and test a device |
| `migrations/014_push.sql` (new) | `push_devices`, how far each mailbox was looked at, and reminders given |
| `app.py`, `backup.py` | Start and stop the listener; confirm the key is backed up |

**Message format.** Apple's newer declarative format, which the service worker also reads for every other
browser. On recent Apple devices the notification then shows even if the service worker fails.

**Sending** uses the `cryptography` package Inbox already has, tested against the standard's own published
example (RFC 8291), rather than adding a push library.

**Not done: live updates.** Each open Inbox tab's live updates hold one of the server's request threads, and
there are 40. From reading the code (not load-tested), more than about 40 open tabs could stall Inbox for
everyone. The listener in `watch.py` could feed the tabs as well, which would remove that limit.

## 7. Still to check on real devices

The tests use a real mail server and open each message with a device's own key, and a real browser shows
and opens one. Only real devices can show that Apple's, Google's and Microsoft's services deliver them:
an iPhone from its Home Screen, an Android phone, a Mac and a Windows PC, each with Inbox closed.

## Sources

- [Meet Declarative Web Push (WebKit)](https://webkit.org/?p=16535)
- [Web Push for Web Apps on iOS and iPadOS (WebKit)](https://webkit.org/?p=13878)
- [Sending web push notifications (Apple)](https://developer.apple.com/documentation/usernotifications/sending-web-push-notifications-in-web-apps-and-browsers.md)
- [Reports of iOS subscriptions ending (WebKit bug 273063)](https://bugs.webkit.org/show_bug.cgi?id=273063)
- [JMAP Email Delivery Push Notifications, draft 04 (IETF)](https://datatracker.ietf.org/doc/draft-ietf-jmap-emailpush/04/)
