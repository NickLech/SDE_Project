"""Identity service: Google login, users/roles allowlist, JWT issuing and Telegram links."""
import logging

import uvicorn
from fastapi import FastAPI
from starlette.middleware.sessions import SessionMiddleware

from common.tokens import secret
from components import config
from components.db import init_db
from components.routes_auth import router as auth_router
from components.routes_telegram import router as telegram_router
from components.routes_users import router as users_router

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")

app = FastAPI(title="Identity service")
# Only holds the short-lived OAuth state/nonce during the Google redirect.
app.add_middleware(SessionMiddleware, secret_key=secret(), same_site="lax", https_only=config.COOKIE_SECURE,
                   max_age=600, session_cookie="oauth_state")
app.include_router(auth_router)
app.include_router(users_router)
app.include_router(telegram_router)


@app.get("/health")
def health():
    return {"status": "ok"}


init_db()

if __name__ == "__main__":
    uvicorn.run(app, host="0.0.0.0", port=config.PORT)
