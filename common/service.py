"""Startup shared by the FastAPI services.

    app = create_app(title=..., description=...)   logging, and a FastAPI app with GET /health
                                                   (compose healthcheck)
    run(app, PORT)                                 uvicorn on 0.0.0.0:PORT
"""
import logging

import uvicorn
from fastapi import FastAPI


def create_app(**kwargs):
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
    # No line for every outgoing request (the Telegram adapter's URLs would show the bot token)
    logging.getLogger("httpx").setLevel(logging.WARNING)
    app = FastAPI(**kwargs)

    @app.get("/health")
    def health():
        return {"status": "ok"}

    return app


def run(app, port):
    uvicorn.run(app, host="0.0.0.0", port=port)
