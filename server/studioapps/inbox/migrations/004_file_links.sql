-- 004: "anyone with the link" for Files (links.py). A file or folder in a person's own files
-- that anyone with the link can see and download, without signing in. The token is the link;
-- turning the link off deletes the row, so the old link stops working.
CREATE TABLE file_links (
    token       TEXT PRIMARY KEY,
    mailbox_id  TEXT NOT NULL REFERENCES mailboxes (id) ON DELETE CASCADE,
    node_id     TEXT NOT NULL,          -- `<space>.<id>`, in the mailbox's own files
    created_by  TEXT NOT NULL,
    created_at  TEXT NOT NULL,
    UNIQUE (mailbox_id, node_id)
);

-- A single file shared with a person here (folders are shared by the mail server itself, which
-- shares only folders). They see it in Files > Shared with me, to view and download.
CREATE TABLE file_grants (
    id          TEXT PRIMARY KEY,
    mailbox_id  TEXT NOT NULL REFERENCES mailboxes (id) ON DELETE CASCADE,  -- whose file it is
    node_id     TEXT NOT NULL,                                               -- `<space>.<id>` in their files
    grantee_id  TEXT NOT NULL REFERENCES mailboxes (id) ON DELETE CASCADE,  -- who it's shared with
    created_at  TEXT NOT NULL,
    UNIQUE (mailbox_id, node_id, grantee_id)
);
CREATE INDEX file_grants_grantee ON file_grants (grantee_id);
