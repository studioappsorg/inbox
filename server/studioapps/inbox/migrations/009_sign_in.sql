-- 009: signing in on its own, without StudioHub (signin.py): invitations and password resets by
-- email, and two-step sign-in with an authenticator app, passkeys and recovery codes.
-- Behind StudioHub these tables stay empty: the hub signs people in.

-- Where a password reset link goes: an address outside this Inbox, as people can't read their
-- Inbox mail when they can't sign in. Empty: their sign-in email, unless that's a mailbox here.
ALTER TABLE users ADD COLUMN recovery_email TEXT NOT NULL DEFAULT '';

-- One-off links: an invitation (choose a password and sign in) or a password reset.
-- The link holds a random token; only its SHA-256 is stored.
CREATE TABLE user_links (
    token_hash  TEXT PRIMARY KEY,
    user_id     TEXT NOT NULL REFERENCES users (id) ON DELETE CASCADE,
    purpose     TEXT NOT NULL CHECK (purpose IN ('invite', 'reset')),
    created_at  TEXT NOT NULL,
    expires_at  TEXT NOT NULL,
    used_at     TEXT
);
CREATE INDEX user_links_by_user ON user_links (user_id);

-- A second step: one authenticator app per person, and any number of named passkeys.
CREATE TABLE mfa_factors (
    id            TEXT PRIMARY KEY,
    user_id       TEXT NOT NULL REFERENCES users (id) ON DELETE CASCADE,
    kind          TEXT NOT NULL CHECK (kind IN ('totp', 'passkey')),
    name          TEXT NOT NULL DEFAULT '',
    secret        TEXT NOT NULL DEFAULT '',   -- totp: sealed with Inbox's own key (secretbox)
    last_step     INTEGER,                    -- totp: the last time step used, so no code works twice
    credential_id TEXT UNIQUE,                -- passkey
    public_key    TEXT NOT NULL DEFAULT '',   -- passkey
    sign_count    INTEGER NOT NULL DEFAULT 0, -- passkey
    created_at    TEXT NOT NULL,
    last_used_at  TEXT
);
CREATE INDEX mfa_factors_by_user ON mfa_factors (user_id);

-- Ten single-use codes for when the phone is lost; only their hashes.
CREATE TABLE recovery_codes (
    user_id    TEXT NOT NULL REFERENCES users (id) ON DELETE CASCADE,
    code_hash  TEXT NOT NULL,
    created_at TEXT NOT NULL,
    used_at    TEXT,
    PRIMARY KEY (user_id, code_hash)
);

-- A sign-in halfway through: the password was right, the second step is still to come; or a
-- passkey sign-in waiting for the device's answer. Lives ten minutes.
CREATE TABLE login_steps (
    token_hash TEXT PRIMARY KEY,
    user_id    TEXT REFERENCES users (id) ON DELETE CASCADE,
    purpose    TEXT NOT NULL,
    challenge  TEXT NOT NULL DEFAULT '',
    attempts   INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL
);

-- Settings > Branding on its own: the logo for Inbox's emails, kept here so backups take it.
-- Served at /p/logo/<name> (mail apps fetch it without signing in). Behind StudioHub the logo is the hub's.
CREATE TABLE brand_files (
    name       TEXT PRIMARY KEY,  -- logo-<first 12 of its SHA-256>.<png|jpg|gif|webp>
    type       TEXT NOT NULL,
    data       BLOB NOT NULL,
    created_at TEXT NOT NULL
);
