"""History service (data layer): what the field reported over time (see schema.sql). Only
services call it, with a service token: field_insight writes the samples and reads them back.

Times are UTC, ISO 8601: '2026-12-04T10:15:00Z' (a value without offset is taken as UTC).
Samples older than RETENTION_DAYS (env, default 30) are deleted.
API docs: http://localhost:5700/docs
"""
import json
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Annotated, Literal, Optional

from fastapi import Depends, Query
from pydantic import AfterValidator, BaseModel, Field

from common import db
from common.auth import require_service
from common.service import create_app, run

PORT = 5700
DB_PATH = "/data/history.db"
SCHEMA = Path(__file__).resolve().parent / "schema.sql"
RETENTION_DAYS = int(os.environ.get("RETENTION_DAYS", 30))
UTC_FMT = "%Y-%m-%dT%H:%M:%SZ"
DB = db.database(DB_PATH)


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


def sample_out(row):
    return {**dict(row), "sprinkler": bool(row["sprinkler"]), "rain": bool(row["rain"]),
            "sensors": json.loads(row["sensors"])}


app = create_app(title="History service",
                 description="Samples of every zone over time. Every route except /health needs a service token "
                             "(`python -m common.tokens <name>`). Times are UTC.")
service = [Depends(require_service)]


@app.post("/samples", status_code=204, dependencies=service)
def add_samples(samples: list[Sample], conn=DB):
    """Store a batch of samples (one per zone, the same time). The samples of those zones older
    than RETENTION_DAYS are deleted in the same go."""
    conn.executemany(
        "INSERT OR REPLACE INTO samples VALUES (:zone, :at, :soil, :threshold, :temperature, :humidity, :vpd, "
        ":sprinkler, :rain, :mode, :reason, :sensors)",
        [s.model_dump() | {"sensors": json.dumps(s.sensors)} for s in samples])
    cutoff = (datetime.now(timezone.utc) - timedelta(days=RETENTION_DAYS)).strftime(UTC_FMT)
    # per zone: the primary key (zone, at) makes each delete a range of the index, not a scan
    conn.executemany("DELETE FROM samples WHERE zone = ? AND at < ?", [(z, cutoff) for z in {s.zone for s in samples}])


@app.get("/samples", dependencies=service)
def get_samples(zone: str,
                start: Optional[UtcTime] = Query(None, alias="from", description="Included, default the oldest"),
                end: Optional[UtcTime] = Query(None, alias="to", description="Excluded, default the newest"),
                conn=DB):
    """The samples of a zone in [from, to), oldest first, e.g. from=2026-12-04T10:00:00Z."""
    sql, params = "SELECT * FROM samples WHERE zone = ?", [zone]
    if start:
        sql, params = sql + " AND at >= ?", params + [start]
    if end:
        sql, params = sql + " AND at < ?", params + [end]
    return [sample_out(row) for row in conn.execute(sql + " ORDER BY at", params)]


if __name__ == "__main__":
    db.init(DB_PATH, SCHEMA)
    run(app, PORT)
