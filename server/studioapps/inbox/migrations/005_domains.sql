-- 005: more than one domain (domains.py, docs/Domains-Design.md). Each domain the business
-- receives mail for; one is the default, where new people get their address. An address is now
-- unique per domain (jane@ can be on two domains), so mailboxes and aliases are rebuilt with a
-- domain_id. An existing install's domain (settings 'mail') becomes its default domain.

CREATE TABLE domains (
    id          TEXT PRIMARY KEY,
    name        TEXT NOT NULL UNIQUE,               -- lower case, e.g. yourbakery.com.au
    server_id   TEXT NOT NULL DEFAULT '',            -- the mail server's id for it
    is_default  INTEGER NOT NULL DEFAULT 0,
    catch_all   TEXT REFERENCES mailboxes (id) ON DELETE SET NULL,  -- mail to unknown addresses
    created_at  TEXT NOT NULL
);
CREATE UNIQUE INDEX domains_one_default ON domains (is_default) WHERE is_default = 1;

INSERT INTO domains (id, name, server_id, is_default, created_at)
SELECT 'dom_' || upper(hex(randomblob(13))),
       lower(json_extract(value, '$.domain')),
       coalesce(json_extract(value, '$.server_domain_id'), ''),
       1,
       strftime('%Y-%m-%dT%H:%M:%SZ', 'now')
FROM settings
WHERE key = 'mail' AND coalesce(json_extract(value, '$.domain'), '') != '';

CREATE TABLE mailboxes_new (
    id              TEXT PRIMARY KEY,
    kind            TEXT NOT NULL CHECK (kind IN ('person', 'shared')),
    user_id         TEXT REFERENCES users (id) ON DELETE SET NULL,
    local_part      TEXT NOT NULL,          -- before the @
    domain_id       TEXT REFERENCES domains (id),  -- after the @
    display_name    TEXT NOT NULL DEFAULT '',
    server_id       TEXT,
    credential      TEXT,
    quota_gb        REAL NOT NULL DEFAULT 5,
    status          TEXT NOT NULL DEFAULT 'active'
                    CHECK (status IN ('active', 'disabled', 'forwarding')),
    forward_to      TEXT REFERENCES mailboxes (id) ON DELETE SET NULL,
    delete_after    TEXT,
    reminded_at     TEXT,
    warned_level    INTEGER NOT NULL DEFAULT 0,
    created_at      TEXT NOT NULL,
    updated_at      TEXT NOT NULL
);
INSERT INTO mailboxes_new (id, kind, user_id, local_part, domain_id, display_name, server_id, credential,
    quota_gb, status, forward_to, delete_after, reminded_at, warned_level, created_at, updated_at)
SELECT id, kind, user_id, local_part, (SELECT id FROM domains WHERE is_default = 1), display_name,
    server_id, credential, quota_gb, status, forward_to, delete_after, reminded_at, warned_level,
    created_at, updated_at
FROM mailboxes;
DROP TABLE mailboxes;
ALTER TABLE mailboxes_new RENAME TO mailboxes;
CREATE UNIQUE INDEX mailboxes_by_person ON mailboxes (user_id) WHERE kind = 'person' AND user_id IS NOT NULL;
CREATE UNIQUE INDEX mailboxes_by_address ON mailboxes (local_part, ifnull(domain_id, ''));

CREATE TABLE aliases_new (
    id         TEXT PRIMARY KEY,
    mailbox_id TEXT NOT NULL REFERENCES mailboxes (id) ON DELETE CASCADE,
    local_part TEXT NOT NULL,
    domain_id  TEXT REFERENCES domains (id),
    created_at TEXT NOT NULL
);
INSERT INTO aliases_new (id, mailbox_id, local_part, domain_id, created_at)
SELECT id, mailbox_id, local_part, (SELECT id FROM domains WHERE is_default = 1), created_at
FROM aliases;
DROP TABLE aliases;
ALTER TABLE aliases_new RENAME TO aliases;
CREATE UNIQUE INDEX aliases_by_address ON aliases (local_part, ifnull(domain_id, ''));
CREATE INDEX aliases_by_mailbox ON aliases (mailbox_id);
