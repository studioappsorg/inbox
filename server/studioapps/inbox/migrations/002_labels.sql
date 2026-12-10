-- 002: labels. A mailbox's own list of labels (a shared mailbox's are everyone's in it). A
-- message has a label when it carries the label's keyword in the mail server (JMAP keywords,
-- IMAP flags), so labels go with the message from folder to folder. Only the names and colours
-- live here: renaming a label changes nothing on the messages.
CREATE TABLE labels (
    id         TEXT PRIMARY KEY,
    mailbox_id TEXT NOT NULL REFERENCES mailboxes (id) ON DELETE CASCADE,
    name       TEXT NOT NULL,
    colour     TEXT NOT NULL DEFAULT 'blue',
    keyword    TEXT NOT NULL UNIQUE,  -- the id in lower case (keywords are case-insensitive)
    created_at TEXT NOT NULL
);
CREATE UNIQUE INDEX labels_by_name ON labels (mailbox_id, name COLLATE NOCASE);
