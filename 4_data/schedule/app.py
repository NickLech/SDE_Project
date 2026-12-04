"""Schedule service (data layer): stores the suspend/irrigate windows of each zone.
API docs: http://localhost:5300/docs"""
import logging

import uvicorn
from fastapi import FastAPI

from common.tokens import secret
from components import config
from components.db import init_db
from components.routes_windows import router as windows_router

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")

secret()    # fail at startup, not at the first request, if JWT_SECRET is missing

app = FastAPI(
    title="Schedule service",
    description="Suspend/irrigate windows per zone, in Europe/Rome time. Outside every window a zone is in "
                "auto (the central node decides). Every /windows route needs a service token "
                "(`python -m common.tokens <name>`).",
)
app.include_router(windows_router)


@app.get("/health")
def health():
    return {"status": "ok"}


init_db()

if __name__ == "__main__":
    uvicorn.run(app, host="0.0.0.0", port=config.PORT)
