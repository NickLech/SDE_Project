import sqlite3
from pathlib import Path

from components.config import DB_PATH

SCHEMA = Path(__file__).resolve().parent.parent / "schema.sql"


def connect():
    conn = sqlite3.connect(DB_PATH, timeout=10, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    conn = connect()
    conn.execute("PRAGMA journal_mode = WAL")
    conn.executescript(SCHEMA.read_text(encoding="utf-8"))
    conn.commit()
    conn.close()


def get_db():
    """FastAPI dependency: one connection per request, committed on success."""
    conn = connect()
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def window_out(row):
    return {
        "id": row["id"],
        "zone": row["zone"],
        "mode": row["mode"],
        "repeat": row["repeat"],
        "start": row["start_at"],
        "end": row["end_at"],
        "days": row["days"].split(",") if row["days"] else None,
        "note": row["note"],
        "created_by": row["created_by"],
        "created_at": row["created_at"],
    }
