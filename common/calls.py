"""Calls from one service to the services below it.

    services = Calls("irrigation_control", timeout=5)
    await services.call("GET", url)                   with our own service token (60 s)
    await services.call("GET", url, token=user)       with the user's token (e.g. identity's /users/me)
    await services.aclose()                           at shutdown

A 401/403/404/422 from the service called is passed on to our caller as it is (bad token,
unknown window, invalid time...); anything else, or no answer, becomes a 502.
"""
import httpx
from fastapi import HTTPException

from common.tokens import create_token

PASS_THROUGH = {401, 403, 404, 422}


class Calls:
    def __init__(self, name, timeout):
        self.name = name
        self.client = httpx.AsyncClient(timeout=timeout)

    async def call(self, method, url, token=None, **kwargs):
        """The answer's JSON (None if empty); kwargs go to httpx (json=, params=)."""
        headers = {"Authorization": f"Bearer {token or create_token(self.name, 'service', 60)}"}
        try:
            resp = await self.client.request(method, url, headers=headers, **kwargs)
        except httpx.HTTPError as exc:
            raise HTTPException(502, f"{url}: {type(exc).__name__} {exc}".strip())
        if resp.status_code >= 400:
            try:
                detail = resp.json().get("detail", resp.text)
            except ValueError:
                detail = resp.text
            raise HTTPException(resp.status_code if resp.status_code in PASS_THROUGH else 502, detail)
        return resp.json() if resp.content else None

    async def aclose(self):
        await self.client.aclose()
