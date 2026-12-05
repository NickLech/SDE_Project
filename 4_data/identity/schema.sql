-- Identity service: SQLite schema.
-- Apply at startup with: PRAGMA foreign_keys = ON; then executescript(schema.sql).
-- All timestamps are UTC, ISO 8601 text (e.g. 2026-12-02T10:15:00Z).

PRAGMA foreign_keys = ON;

-- Roles are fixed and seeded below; permissions are checked by command_policy.
CREATE TABLE IF NOT EXISTS roles (
    name        TEXT PRIMARY KEY,            -- admin | operator | viewer
    description TEXT NOT NULL
);

INSERT OR IGNORE INTO roles (name, description) VALUES
    ('admin',    'the owner of the field, can manage users and roles'),
    ('operator', 'the worker responsible for irrigation commands (pause, schedule, rain mode), read data'),
    ('viewer',   'a read-only user, can view data but not change anything');

-- Allowlist: a Google account can log in only if its email is here and active=1.
CREATE TABLE IF NOT EXISTS users (
    id                 INTEGER PRIMARY KEY AUTOINCREMENT,
    email              TEXT NOT NULL UNIQUE COLLATE NOCASE,
    google_sub         TEXT UNIQUE,          -- filled at first login, then checked on every login
    display_name       TEXT,
    role               TEXT NOT NULL DEFAULT 'viewer' REFERENCES roles(name),
    active             INTEGER NOT NULL DEFAULT 1 CHECK (active IN (0, 1)),
    created_at         TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
    last_login_at      TEXT,
    telegram_chat_id   INTEGER               -- Telegram chat that receives the notifications, NULL if not linked
);                                           -- (added by init_db to a database created before it)

-- One-time codes to link a Telegram chat: the user sends "/start <code>" to the bot.
CREATE TABLE IF NOT EXISTS telegram_codes (
    code        TEXT PRIMARY KEY,
    user_id     INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    expires_at  TEXT NOT NULL
);

-- Optional: lets you revoke a token before it expires (check jti on each request).
CREATE TABLE IF NOT EXISTS revoked_tokens (
    jti         TEXT PRIMARY KEY,
    expires_at  TEXT NOT NULL                -- rows can be purged after this time
);

-- Audit trail of identity events (login, denied login, user and role changes).
CREATE TABLE IF NOT EXISTS auth_events (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    at          TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
    user_id     INTEGER REFERENCES users(id) ON DELETE SET NULL,
    email       TEXT,                        -- kept even if the login was denied
    event       TEXT NOT NULL,               -- login_ok | login_denied | user_created | role_changed | user_deleted
                                             -- | telegram_linked | telegram_unlinked
    detail      TEXT
);

CREATE INDEX IF NOT EXISTS idx_auth_events_at ON auth_events(at);

-- The first admin comes from ADMIN_EMAIL at startup (done in code, not here):
--   INSERT OR IGNORE INTO users (email, role) VALUES (:admin_email, 'admin');
