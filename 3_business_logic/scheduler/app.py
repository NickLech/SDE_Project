"""Scheduler service (business logic): turns the stored windows into the mode of each
zone (auto / suspend / irrigate) at a given time or over a period.
API docs: http://localhost:5400/docs"""
import logging

import uvicorn
from fastapi import FastAPI

from common.tokens import secret
from components import config
from components.routes import router

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")

secret()    # fail at startup, not at the first request, if JWT_SECRET is missing

app = FastAPI(
    title="Scheduler service",
    description="Resolves the schedule windows into the mode of each zone. Overlaps: suspend > irrigate > auto "
                "(auto = no window, the central node decides). Times are Europe/Rome, YYYY-MM-DDTHH:MM. "
                "Every route except /health needs a service token (`python -m common.tokens <name>`).",
)
app.include_router(router)


@app.get("/health")
def health():
    return {"status": "ok"}


if __name__ == "__main__":
    uvicorn.run(app, host="0.0.0.0", port=config.PORT)
