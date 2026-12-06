import os

PORT = 5200
DB_PATH = "/data/identity.db"
JWT_TTL_S = 3600                # a dashboard session
TELEGRAM_CODE_TTL_S = 600       # a Telegram link code is valid this long
TELEGRAM_TOKEN_TTL_S = 300      # a token of the bot acting for a user
COOKIE_SECURE = False           # True only if the dashboard is served over HTTPS

GOOGLE_CLIENT_ID = os.environ.get("GOOGLE_CLIENT_ID", "")
GOOGLE_CLIENT_SECRET = os.environ.get("GOOGLE_CLIENT_SECRET", "")
OAUTH_REDIRECT_URI = os.environ.get("OAUTH_REDIRECT_URI", "http://localhost:5200/auth/callback")
DASHBOARD_URL = os.environ.get("DASHBOARD_URL", "http://localhost:8050").rstrip("/")

ADMIN_EMAIL = os.environ.get("ADMIN_EMAIL", "").strip().lower()
# Testing only: enables POST /auth/dev-login (login by email, no Google). Never enable in production.
DEV_LOGIN = os.environ.get("DEV_LOGIN", "0") == "1"
