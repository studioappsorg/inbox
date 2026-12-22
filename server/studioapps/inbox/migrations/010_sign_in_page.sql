-- 010: "Keep me signed in" on the sign-in page. Without it the session ends when the browser closes
-- (no expiry on the cookie) and after 12 hours without use, rather than 30 days.
ALTER TABLE sessions ADD COLUMN remember INTEGER NOT NULL DEFAULT 1;
