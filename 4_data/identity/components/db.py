import logging
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from components.config import ADMIN_EMAIL, DB_PATH

log = logging.getLogger("identity.db")
SCHEMA = Path(__file__).resolve().parent.parent / "schema.sql"


def iso(dt):
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def now_iso():
    return iso(datetime.now(timezone.utc))


def connect():
    conn = sqlite3.connect(DB_PATH, timeout=10, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def init_db():
    conn = connect()
    conn.execute("PRAGMA journal_mode = WAL")
    conn.executescript(SCHEMA.read_text(encoding="utf-8"))
    if "telegram_chat_id" not in {column["name"] for column in conn.execute("PRAGMA table_info(users)")}:
        conn.execute("ALTER TABLE users ADD COLUMN telegram_chat_id INTEGER")    # a database older than it
    if ADMIN_EMAIL:
        conn.execute("INSERT OR IGNORE INTO users (email, role) VALUES (?, 'admin')", (ADMIN_EMAIL,))
        log.info("admin seeded: %s", ADMIN_EMAIL)
    conn.commit()
    conn.close()


def get_db():
    """FastAPI dependency: one connection per request, committed on success. Use it as
    Depends(get_db, scope="function"): the commit then happens when the route returns, before
    the response is sent. By default FastAPI runs the code after `yield` once the response is
    out, so a call made right after this one could still read the old data."""
    conn = connect()
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def log_event(db, event, user_id=None, email=None, detail=None):
    db.execute("INSERT INTO auth_events (user_id, email, event, detail) VALUES (?, ?, ?, ?)",
               (user_id, email, event, detail))


def user_out(row):
    return {"id": row["id"], "email": row["email"], "display_name": row["display_name"], "role": row["role"],
            "active": bool(row["active"]), "created_at": row["created_at"], "last_login_at": row["last_login_at"],
            "telegram_linked": row["telegram_chat_id"] is not None}


def active_admins_except(db, user_id):
    return db.execute("SELECT COUNT(*) FROM users WHERE role = 'admin' AND active = 1 AND id != ?",
                      (user_id,)).fetchone()[0]
