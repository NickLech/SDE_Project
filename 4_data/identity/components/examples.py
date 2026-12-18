"""Real answers of the identity service, shown as the examples in /docs."""

USER = {"id": 2, "email": "anna.rossi@example.com", "display_name": "Anna Rossi", "role": "operator", "active": True,
        "created_at": "2026-12-18T14:43:47Z", "last_login_at": "2026-12-18T14:43:47Z", "telegram_linked": True}
ADMIN = {"id": 1, "email": "admin@example.com", "display_name": "Marco Bianchi", "role": "admin", "active": True,
         "created_at": "2026-12-18T14:42:09Z", "last_login_at": "2026-12-18T14:43:47Z", "telegram_linked": True}
CHAT_ID = 418093345     # Anna's chat
RECIPIENTS = [
    {"id": 1, "email": "admin@example.com", "display_name": "Marco Bianchi", "role": "admin", "chat_id": 377210958},
    {"id": 2, "email": "anna.rossi@example.com", "display_name": "Anna Rossi", "role": "operator", "chat_id": CHAT_ID}]
TOKEN = ("eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJzdWIiOiIyIiwicm9sZSI6Im9wZXJhdG9yIiwianRpIjoiZDE0OTI0MmUyMWFk"
         "NGRhYThlOWQxYmE3NmMyNzcyNmUiLCJpYXQiOjE3OTc2MDUwMjcsImV4cCI6MTc5NzYwODYyNywiZW1haWwiOiJhbm5hLnJvc3NpQGV4"
         "YW1wbGUuY29tIn0.3Hf6OdCIrxwFNzbqtVlT2wNTSdQLqZXvw-mzSpwQOr0")
