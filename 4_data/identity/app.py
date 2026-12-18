"""Identity service (data layer): Google login, the users and their roles (the allowlist),
session tokens and Telegram links (see schema.sql).
API docs: http://localhost:5200/docs
"""
from starlette.middleware.sessions import SessionMiddleware

from common.service import create_app, run
from common.tokens import SECRET
from components import config
from components.db import init_db
from components.routes_auth import router as auth_router
from components.routes_telegram import router as telegram_router
from components.routes_users import router as users_router

DESCRIPTION = """\
**Data layer.** Stores the users, their roles and their Telegram links, and issues the tokens that every
other service checks. Users sign in with **Google**.

**Called by:** the **dashboard** (sign-in, user management, Telegram linking), **irrigation_control** and
**field_insight** (who is calling), **telegram_assistant** (chat links) and **notification** (who receives
the alerts).

**Access:** `/auth` routes are public; `/users` routes need a user token (managing users needs an admin);
`/telegram` routes need a service token."""

app = create_app(title="Identity service",
                 description=DESCRIPTION)
# Only holds the short-lived OAuth state/nonce during the Google redirect.
app.add_middleware(SessionMiddleware, secret_key=SECRET, same_site="lax", https_only=config.COOKIE_SECURE,
                   max_age=600, session_cookie="oauth_state")
app.include_router(auth_router)
app.include_router(users_router)
app.include_router(telegram_router)

if __name__ == "__main__":
    init_db()
    run(app, config.PORT)
