-- 014: notifications (push.py, watch.py; docs/Notifications-Design.md).
-- A browser or installed app that shows them. It belongs to the sign-in it was turned on in: signing
-- out there, a new password or the person going ends that sign-in, and this with it.
CREATE TABLE push_devices (
    id            TEXT PRIMARY KEY,
    session_hash  TEXT NOT NULL REFERENCES sessions (token_hash) ON DELETE CASCADE,
    user_id       TEXT NOT NULL REFERENCES users (id) ON DELETE CASCADE,
    endpoint_hash TEXT NOT NULL UNIQUE,   -- SHA-256: which device, without saying where it is
    sealed        TEXT NOT NULL,          -- its push address and keys (secretbox)
    label         TEXT NOT NULL,
    time_zone     TEXT NOT NULL DEFAULT 'UTC',
    mail          INTEGER NOT NULL DEFAULT 1,
    calendar      INTEGER NOT NULL DEFAULT 1,
    private       INTEGER NOT NULL DEFAULT 0,   -- 1: "New email", not who from or what about
    shared        TEXT NOT NULL DEFAULT '[]',   -- shared mailboxes it's told about too (ids)
    created_at    TEXT NOT NULL,
    updated_at    TEXT NOT NULL
);
CREATE INDEX push_devices_by_user ON push_devices (user_id);

-- How far each person's mailboxes have been looked at, so nothing is told twice or missed.
CREATE TABLE push_seen (
    user_id     TEXT NOT NULL REFERENCES users (id) ON DELETE CASCADE,
    mailbox_id  TEXT NOT NULL REFERENCES mailboxes (id) ON DELETE CASCADE,
    state       TEXT NOT NULL,
    PRIMARY KEY (user_id, mailbox_id)
);

-- Reminders already given (kept two days), so a restart doesn't give them again.
CREATE TABLE push_reminders (
    device_id   TEXT NOT NULL REFERENCES push_devices (id) ON DELETE CASCADE,
    reminder    TEXT NOT NULL,
    given_at    TEXT NOT NULL,
    PRIMARY KEY (device_id, reminder)
);
