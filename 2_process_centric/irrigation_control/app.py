"""Irrigation control (process-centric): schedules suspend/irrigate windows by composing
identity, schedule, scheduler and field adapter, and keeps the field in the scheduled mode.
It also sets the rain override of the field simulator (PUT /rain-mode).
API docs: http://localhost:5600/docs"""
import asyncio
import logging
from contextlib import asynccontextmanager

import uvicorn
from fastapi import FastAPI

from components import clients, config
from components.apply import reconcile_loop
from components.routes import router

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")


@asynccontextmanager
async def lifespan(_app):
    task = asyncio.create_task(reconcile_loop())
    yield
    task.cancel()
    await clients.client.aclose()


app = FastAPI(
    title="Irrigation control",
    description="Schedules suspend/irrigate windows per zone and applies them to the field, and sets the rain "
                "override of the field simulator. Needs a user token "
                "(the dashboard session); viewers can read, operators and admins can change. "
                "Times are Europe/Rome, YYYY-MM-DDTHH:MM.",
    lifespan=lifespan,
)
app.include_router(router)


@app.get("/health")
def health():
    return {"status": "ok"}


if __name__ == "__main__":
    uvicorn.run(app, host="0.0.0.0", port=config.PORT)
