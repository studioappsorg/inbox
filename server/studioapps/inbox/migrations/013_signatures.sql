-- 013: a signature of its own for an address (signatures.py). Kept with the person's own mailbox, for
-- any address they send from, shared mailboxes' included. No row: the usual signature (mail_prefs).
-- An empty one: no signature on mail from that address.
CREATE TABLE signatures (
    mailbox_id  TEXT NOT NULL REFERENCES mailboxes (id) ON DELETE CASCADE,
    address     TEXT NOT NULL,                      -- lower case
    signature   TEXT NOT NULL,
    updated_at  TEXT NOT NULL,
    PRIMARY KEY (mailbox_id, address)
);
