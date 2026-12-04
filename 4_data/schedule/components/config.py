import os

PORT = int(os.environ.get("PORT", "5300"))
DB_PATH = os.environ.get("DB_PATH", "/data/schedule.db")
