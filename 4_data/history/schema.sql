-- History service: SQLite schema, applied at startup (executescript).
--
-- samples   what central reported for one zone at one time, recorded every few seconds
--           by field_insight; the oldest are dropped after RETENTION_DAYS.
--
-- Times are UTC, ISO 8601 with Z (e.g. 2026-12-04T10:15:00Z): one fixed format, so text
-- order is time order and the time ranges are plain text comparisons.

CREATE TABLE IF NOT EXISTS samples (
    zone         TEXT NOT NULL,
    at           TEXT NOT NULL,
    soil         REAL NOT NULL,       -- median soil moisture, %
    threshold    REAL NOT NULL,       -- soil moisture below which central irrigates, %
    temperature  REAL NOT NULL,       -- air, degC
    humidity     REAL NOT NULL,       -- air, % RH
    vpd          REAL NOT NULL,       -- vapour pressure deficit, kPa
    sprinkler    INTEGER NOT NULL,    -- 1 on, 0 off
    rain         INTEGER NOT NULL,    -- 1 raining, 0 dry
    mode         TEXT NOT NULL,       -- schedule mode: auto | suspend | irrigate
    reason       TEXT NOT NULL,       -- central's decision reason
    sensors      TEXT NOT NULL,       -- JSON, each soil sensor: {"soil-zone1-1": 41.2, ...}
    PRIMARY KEY (zone, at)            -- also the index of every query (one zone, a time range)
) WITHOUT ROWID;
