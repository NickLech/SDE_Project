"""Startup shared by the FastAPI services.

    app = create_app(title=..., description=...)   logging, and a FastAPI app with GET /health
                                                   (compose healthcheck)
    @app.get(..., responses=example({...}))        a real answer, shown as the route's example in /docs
    run(app, PORT)                                 uvicorn on 0.0.0.0:PORT
"""
import logging

import uvicorn
from fastapi import FastAPI

EXAMPLES = []   # every example() as written (see openapi() in create_app)


def example(value=None, status=200, **named):
    """For a route's `responses=`: `value`, a real answer, is its example in /docs; or several, by name
    (`allowed={...}, denied={...}`), to pick from."""
    content = {"examples": {name: {"value": v} for name, v in named.items()}} if named else {"example": value}
    EXAMPLES.append(content)
    return {status: {"content": {"application/json": content | {"x-example": len(EXAMPLES) - 1}}}}


def create_app(**kwargs):
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
    # No line for every outgoing request (the Telegram adapter's URLs would show the bot token)
    logging.getLogger("httpx").setLevel(logging.WARNING)
    app = FastAPI(**kwargs)

    @app.get("/health", summary="Health check", responses=example({"status": "ok"}))
    def health():
        """Used by Docker Compose to know the service is up."""
        return {"status": "ok"}

    def openapi():
        """FastAPI drops every null from the spec, even inside the examples ("until": null would vanish):
        put each example() back as written, found by its x-example number."""
        if app.openapi_schema is None:
            for path in FastAPI.openapi(app)["paths"].values():
                for operation in path.values():
                    for response in operation["responses"].values():
                        media = response.get("content", {}).get("application/json", {})
                        if "x-example" in media:
                            media.update(EXAMPLES[media.pop("x-example")])
        return app.openapi_schema

    app.openapi = openapi
    return app


def run(app, port):
    uvicorn.run(app, host="0.0.0.0", port=port)
