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

from fastapi import Body, Depends, Query
from pydantic import AfterValidator, BaseModel, Field

from common import db
from common.auth import require_service
from common.service import create_app, example, run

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


DESCRIPTION = """\
**Data layer.** Stores a sample of every zone every 10 seconds (soil, threshold, air, VPD, sprinkler, rain,
mode), kept for 30 days by default.

**Called by:** **field_insight**, which records the samples and reads them for charts and questions about the
past.

**Access:** a service token.

**Times:** UTC."""

app = create_app(title="History service",
                 description=DESCRIPTION)
service = [Depends(require_service)]


# The examples in /docs, real samples. What field_insight sends every 10 s: one per zone, at the same time
EVERY_ZONE = [
    {"zone": "zone1", "at": "2026-12-18T14:43:50Z", "soil": 36.2, "threshold": 24.9, "temperature": 4.21,
     "humidity": 84.3, "vpd": 0.13, "sprinkler": False, "rain": True, "mode": "auto",
     "reason": "raining: not irrigating",
     "sensors": {"soil-zone1-1": 41.02, "soil-zone1-2": 35.77, "soil-zone1-3": 36.25}},
    {"zone": "zone2", "at": "2026-12-18T14:43:50Z", "soil": 38.9, "threshold": 25.5, "temperature": 4.36,
     "humidity": 80.02, "vpd": 0.167, "sprinkler": False, "rain": True, "mode": "suspend",
     "reason": "suspend by schedule: no irrigation",
     "sensors": {"soil-zone2-1": 44.35, "soil-zone2-2": 36.36, "soil-zone2-3": 38.92}},
    {"zone": "zone3", "at": "2026-12-18T14:43:50Z", "soil": 38.4, "threshold": 25.7, "temperature": 4.25,
     "humidity": 78.03, "vpd": 0.182, "sprinkler": False, "rain": True, "mode": "auto",
     "reason": "raining: not irrigating",
     "sensors": {"soil-zone3-1": 38.42, "soil-zone3-2": 35.14, "soil-zone3-3": 40.81}}]
# And what it reads back: one zone over time
ZONE2 = [
    {"zone": "zone2", "at": "2026-12-18T14:43:40Z", "soil": 39.9, "threshold": 25.5, "temperature": 4.36,
     "humidity": 80.02, "vpd": 0.167, "sprinkler": False, "rain": False, "mode": "auto",
     "reason": "soil 40% >= threshold 25%",
     "sensors": {"soil-zone2-1": 45.47, "soil-zone2-2": 37.42, "soil-zone2-3": 39.94}},
    EVERY_ZONE[1]]


@app.post("/samples", summary="Store samples", status_code=204, dependencies=service)
def add_samples(samples: list[Sample] = Body(openapi_examples={"every zone": {
                    "summary": "One sample per zone, at the same time", "value": EVERY_ZONE}}), conn=DB):
    """Saves one sample per zone, all with the same time. Samples older than the retention period are
    removed."""
    conn.executemany(
        "INSERT OR REPLACE INTO samples VALUES (:zone, :at, :soil, :threshold, :temperature, :humidity, :vpd, "
        ":sprinkler, :rain, :mode, :reason, :sensors)",
        [s.model_dump() | {"sensors": json.dumps(s.sensors)} for s in samples])
    cutoff = (datetime.now(timezone.utc) - timedelta(days=RETENTION_DAYS)).strftime(UTC_FMT)
    # per zone: the primary key (zone, at) makes each delete a range of the index, not a scan
    conn.executemany("DELETE FROM samples WHERE zone = ? AND at < ?", [(z, cutoff) for z in {s.zone for s in samples}])


@app.get("/samples", summary="Get samples", dependencies=service, responses=example(ZONE2))
def get_samples(zone: str,
                start: Optional[UtcTime] = Query(None, alias="from", description="Included, default the oldest"),
                end: Optional[UtcTime] = Query(None, alias="to", description="Excluded, default the newest"),
                conn=DB):
    """The samples of a zone in a period, oldest first."""
    sql, params = "SELECT * FROM samples WHERE zone = ?", [zone]
    if start:
        sql, params = sql + " AND at >= ?", params + [start]
    if end:
        sql, params = sql + " AND at < ?", params + [end]
    return [sample_out(row) for row in conn.execute(sql + " ORDER BY at", params)]


if __name__ == "__main__":
    db.init(DB_PATH, SCHEMA)
    run(app, PORT)
