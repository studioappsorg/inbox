-- 003: only I can read my mail (privacy.py, design §8.2). A person's OpenPGP key for their own
-- mailbox: the public half, which the mail server encrypts new mail with, and the private half
-- locked with their passphrase in their browser. Inbox can't open the locked key; it keeps it
-- so the person can read their mail on any computer.
CREATE TABLE mail_keys (
    mailbox_id         TEXT PRIMARY KEY REFERENCES mailboxes (id) ON DELETE CASCADE,
    public_key         TEXT NOT NULL,
    locked_private_key TEXT NOT NULL,
    fingerprint        TEXT NOT NULL,
    server_key_id      TEXT NOT NULL DEFAULT '',  -- the mail server's x:PublicKey id
    encrypting         INTEGER NOT NULL DEFAULT 1, -- 0: turned off (mail already encrypted stays so)
    existing           TEXT NOT NULL DEFAULT 'not-started'
                       CHECK (existing IN ('not-started', 'running', 'done')),
    existing_done      INTEGER NOT NULL DEFAULT 0,
    existing_total     INTEGER NOT NULL DEFAULT 0,
    existing_cursor    TEXT NOT NULL DEFAULT '',  -- the receivedAt reached, oldest first
    existing_skip      INTEGER NOT NULL DEFAULT 0, -- messages at exactly that time already done
    created_at         TEXT NOT NULL,
    updated_at         TEXT NOT NULL
);
