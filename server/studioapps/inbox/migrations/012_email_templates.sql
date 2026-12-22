-- 012: the owner's own wording for Inbox's emails (Owner > Email designs; email_design.py).
-- No row: the built-in wording, so upgrades can improve it.
CREATE TABLE email_templates (
    key        TEXT PRIMARY KEY,
    subject    TEXT NOT NULL,
    body       TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
