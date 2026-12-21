-- 008: My Vault, a person's own passwords (vault.py, docs in the passwords repo: Vault-Design.md §4).
-- Everything here is sealed with Inbox's own key (layer 1), and each item's secrets were already
-- locked in the person's browser with a key only their passphrase or recovery code opens (layer 2).
-- It belongs to their own mailbox, so it's kept as long as their mail is and goes with it.

CREATE TABLE vault_keys (
    mailbox_id  TEXT PRIMARY KEY REFERENCES mailboxes (id) ON DELETE CASCADE,
    sealed      TEXT NOT NULL,   -- the vault key, locked by passphrase and by recovery code
    created_at  TEXT NOT NULL,
    updated_at  TEXT NOT NULL
);

CREATE TABLE vault_items (
    id          TEXT PRIMARY KEY,  -- made in the browser: an item's secrets are bound to it
    mailbox_id  TEXT NOT NULL REFERENCES mailboxes (id) ON DELETE CASCADE,
    sealed      TEXT NOT NULL,
    created_at  TEXT NOT NULL,
    updated_at  TEXT NOT NULL
);
CREATE INDEX vault_items_by_mailbox ON vault_items (mailbox_id);

-- A one-off link for someone who has left to take their passwords with them (only its SHA-256).
CREATE TABLE vault_exports (
    token_hash  TEXT PRIMARY KEY,
    mailbox_id  TEXT NOT NULL REFERENCES mailboxes (id) ON DELETE CASCADE,
    expires_at  TEXT NOT NULL,
    used_at     TEXT,
    created_at  TEXT NOT NULL
);
