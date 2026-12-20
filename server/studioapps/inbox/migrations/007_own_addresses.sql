-- 007: a person's own domains and addresses, within limits an Owner sets (own_addresses.py), and an
-- address held for someone invited from StudioHub until they accept (invite_options.py).

-- How many domains and addresses the mailbox's person can add themselves. 0: they can't.
ALTER TABLE mailboxes ADD COLUMN own_domains_max INTEGER NOT NULL DEFAULT 0;
ALTER TABLE mailboxes ADD COLUMN own_addresses_max INTEGER NOT NULL DEFAULT 0;

-- Who added it themselves (NULL: an Owner did). A person's own domain takes only their addresses.
ALTER TABLE domains ADD COLUMN added_by TEXT REFERENCES users (id) ON DELETE SET NULL;
ALTER TABLE aliases ADD COLUMN added_by TEXT REFERENCES users (id) ON DELETE SET NULL;

-- An address chosen when someone was invited, theirs once they accept (StudioHub's person id).
CREATE TABLE held_addresses (
    hub_user_id        TEXT PRIMARY KEY,
    local_part         TEXT NOT NULL,
    domain_id          TEXT NOT NULL REFERENCES domains (id) ON DELETE CASCADE,
    own_domains_max    INTEGER NOT NULL DEFAULT 0,
    own_addresses_max  INTEGER NOT NULL DEFAULT 0,
    held_until         TEXT NOT NULL,
    created_at         TEXT NOT NULL
);
CREATE UNIQUE INDEX held_addresses_by_address ON held_addresses (local_part, domain_id) WHERE local_part != '';
