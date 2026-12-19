-- 006: the name people see on mail from each of a mailbox's addresses (sender_names.py). No row:
-- the person's own name for their mailbox, the mailbox's name for a shared one.
CREATE TABLE sender_names (
    mailbox_id  TEXT NOT NULL REFERENCES mailboxes (id) ON DELETE CASCADE,
    address     TEXT NOT NULL,                      -- lower case, one of the mailbox's addresses
    name        TEXT NOT NULL,
    updated_at  TEXT NOT NULL,
    PRIMARY KEY (mailbox_id, address)
);
