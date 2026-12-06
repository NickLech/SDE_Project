"""SQLite for the data services (identity, schedule, history): one database file each.

    init(path, schema)     at startup: WAL mode, then the schema (CREATE ... IF NOT EXISTS)
    DB = database(path)    the FastAPI dependency: `conn=DB` in a route
"""
import sqlite3
from contextlib import closing

from fastapi import Depends


def connect(path):
    conn = sqlite3.connect(path, timeout=10, check_same_thread=False)   # FastAPI may switch threads
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def init(path, schema):
    with closing(connect(path)) as conn:
        conn.execute("PRAGMA journal_mode = WAL")
        conn.executescript(schema.read_text(encoding="utf-8"))


def database(path):
    """One connection per request, committed if the route succeeds (closed without commit if it
    raises). scope="function": the commit happens before the response is sent; by default FastAPI
    would run it afterwards, and a caller reading right after its write could miss it."""
    def connection():
        conn = connect(path)
        try:
            yield conn
            conn.commit()
        finally:
            conn.close()
    return Depends(connection, scope="function")
