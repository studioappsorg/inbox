-- 011: each person's own look on its own install (My settings > Appearance; looks.py), the same
-- choices StudioHub's Appearance keeps behind it: light or dark, the backgrounds, an accent colour
-- and which side buttons sit.
CREATE TABLE looks (
    user_id    TEXT PRIMARY KEY REFERENCES users (id) ON DELETE CASCADE,
    mode       TEXT NOT NULL,
    light      TEXT NOT NULL,
    dark       TEXT NOT NULL,
    accent     TEXT NOT NULL,
    buttons    TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
