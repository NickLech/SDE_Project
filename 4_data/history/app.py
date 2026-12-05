"""History service (data layer): what the field reported over time (see schema.sql). Only
services call it, with a service token: field_insight writes the samples and reads them back.

Times are UTC, ISO 8601: '2026-12-04T10:15:00Z' (a value without offset is taken as UTC).

Env: PORT, DB_PATH, RETENTION_DAYS, JWT_SECRET. API docs: http://localhost:5700/docs
"""
import json
import os
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Annotated, Literal, Optional

import uvicorn
from fastapi import Depends, FastAPI, Query
from pydantic import AfterValidator, BaseModel, Field

from common.auth import require_service
from common.tokens import secret

PORT = int(os.environ.get("PORT", 5700))
DB_PATH = os.environ.get("DB_PATH", "/data/history.db")
RETENTION_DAYS = int(os.environ.get("RETENTION_DAYS", 30))
SCHEMA = Path(__file__).resolve().parent / "schema.sql"
UTC_FMT = "%Y-%m-%dT%H:%M:%SZ"


def utc(value):
    """Any ISO 8601 date-time -> 'YYYY-MM-DDTHH:MM:SSZ', the only format stored."""
    dt = datetime.fromisoformat(value)
    return (dt.astimezone(timezone.utc) if dt.tzinfo else dt).strftime(UTC_FMT)


UtcTime = Annotated[str, AfterValidator(utc)]


class Sample(BaseModel):
    zone: str
    at: UtcTime
    soil: float = Field(description="Median soil moisture, %")
    threshold: float = Field(description="Soil moisture below which central irrigates, %")
    temperature: float = Field(description="Air temperature, degC")
    humidity: float = Field(description="Air humidity, % RH")
    vpd: float = Field(description="Vapour pressure deficit, kPa")
    sprinkler: bool
    rain: bool
    mode: Literal["auto", "suspend", "irrigate"] = Field(description="Schedule mode of the zone")
    reason: str = Field(description="Central's decision reason")
    sensors: dict[str, float] = Field(description="Each soil sensor's value, %")


def db():
    """FastAPI dependency: one connection per request, committed at the end. FastAPI may run
    the dependency and the route in different worker threads, hence check_same_thread=False."""
    conn = sqlite3.connect(DB_PATH, timeout=10, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


def sample_out(row):
    return {**dict(row), "sprinkler": bool(row["sprinkler"]), "rain": bool(row["rain"]),
            "sensors": json.loads(row["sensors"])}


app = FastAPI(title="History service",
              description="Samples of every zone over time. Every route except /health needs a service token "
                          "(`python -m common.tokens <name>`). Times are UTC.")
service = [Depends(require_service)]


@app.get("/health")
def health():
    return {"status": "ok"}


@app.post("/samples", status_code=204, dependencies=service)
def add_samples(samples: list[Sample], conn=Depends(db)):
    """Store a batch of samples (one per zone, the same time). The samples of those zones older
    than RETENTION_DAYS are deleted in the same go."""
    conn.executemany(
        "INSERT OR REPLACE INTO samples VALUES (:zone, :at, :soil, :threshold, :temperature, :humidity, :vpd, "
        ":sprinkler, :rain, :mode, :reason, :sensors)",
        [s.model_dump() | {"sensors": json.dumps(s.sensors)} for s in samples])
    cutoff = (datetime.now(timezone.utc) - timedelta(days=RETENTION_DAYS)).strftime(UTC_FMT)
    conn.executemany("DELETE FROM samples WHERE zone = ? AND at < ?", [(z, cutoff) for z in {s.zone for s in samples}])


@app.get("/samples", dependencies=service)
def get_samples(zone: str,
                start: Optional[UtcTime] = Query(None, alias="from", description="Included, default the oldest"),
                end: Optional[UtcTime] = Query(None, alias="to", description="Excluded, default the newest"),
                conn=Depends(db)):
    """The samples of a zone in [from, to), oldest first, e.g. from=2026-12-04T10:00:00Z."""
    sql, params = "SELECT * FROM samples WHERE zone = ?", [zone]
    if start:
        sql, params = sql + " AND at >= ?", params + [start]
    if end:
        sql, params = sql + " AND at < ?", params + [end]
    return [sample_out(row) for row in conn.execute(sql + " ORDER BY at", params)]


if __name__ == "__main__":
    secret()    # fail at startup, not at the first request, if JWT_SECRET is missing
    with sqlite3.connect(DB_PATH) as conn:
        conn.execute("PRAGMA journal_mode = WAL")
        conn.executescript(SCHEMA.read_text(encoding="utf-8"))
    uvicorn.run(app, host="0.0.0.0", port=PORT)
