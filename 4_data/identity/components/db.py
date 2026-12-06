import logging
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

from common import db
from components.config import ADMIN_EMAIL, DB_PATH

log = logging.getLogger("identity.db")
SCHEMA = Path(__file__).resolve().parent.parent / "schema.sql"
DB = db.database(DB_PATH)       # the dependency of every route: `conn=DB`


def iso(dt):
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def now_iso():
    return iso(datetime.now(timezone.utc))


def init_db():
    db.init(DB_PATH, SCHEMA)
    if ADMIN_EMAIL:
        with closing(db.connect(DB_PATH)) as conn, conn:     # the inner `with` commits
            conn.execute("INSERT OR IGNORE INTO users (email, role) VALUES (?, 'admin')", (ADMIN_EMAIL,))
        log.info("admin seeded: %s", ADMIN_EMAIL)


def log_event(conn, event, user_id=None, email=None, detail=None):
    conn.execute("INSERT INTO auth_events (user_id, email, event, detail) VALUES (?, ?, ?, ?)",
                 (user_id, email, event, detail))


def user_out(row):
    return {"id": row["id"], "email": row["email"], "display_name": row["display_name"], "role": row["role"],
            "active": bool(row["active"]), "created_at": row["created_at"], "last_login_at": row["last_login_at"],
            "telegram_linked": row["telegram_chat_id"] is not None}


def active_admins_except(conn, user_id):
    return conn.execute("SELECT COUNT(*) FROM users WHERE role = 'admin' AND active = 1 AND id != ?",
                        (user_id,)).fetchone()[0]
