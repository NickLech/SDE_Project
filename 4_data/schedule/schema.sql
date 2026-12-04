-- Schedule service: SQLite schema, applied at startup (executescript).
--
-- A window sets the mode of one zone for a period of time. Outside every window
-- the zone is in "auto" (the central node decides), so "auto" is never stored.
-- Which window wins when two overlap is decided by the scheduler, not here.
--
-- Window times are Europe/Rome wall-clock time, without offset:
--   once    start/end  'YYYY-MM-DDTHH:MM'   e.g. 2026-12-04T08:00 -> 2026-12-05T08:00
--   weekly  start/end  'HH:MM' on `days`     e.g. mon,thu 06:30 -> 06:45
--           an end before the start means the window ends on the next day (22:00 -> 02:00)
-- created_at is UTC, ISO 8601 (e.g. 2026-12-03T10:15:00Z), like the other services.

CREATE TABLE IF NOT EXISTS windows (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    zone        TEXT NOT NULL,
    mode        TEXT NOT NULL CHECK (mode IN ('suspend', 'irrigate')),
    repeat      TEXT NOT NULL CHECK (repeat IN ('once', 'weekly')),
    start_at    TEXT NOT NULL,
    end_at      TEXT NOT NULL,
    days        TEXT,                        -- weekly only: comma-separated, e.g. 'mon,thu'
    note        TEXT,
    created_by  TEXT NOT NULL,               -- email of the user, set by the calling service
    created_at  TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
    CHECK ((repeat = 'once' AND days IS NULL) OR (repeat = 'weekly' AND days IS NOT NULL))
);

CREATE INDEX IF NOT EXISTS idx_windows_zone ON windows(zone);
