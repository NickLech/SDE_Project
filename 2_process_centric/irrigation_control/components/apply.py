"""Keeps the field in the mode the schedule asks for.

apply_modes() compares what the scheduler wants now with what the field adapter has
published, and pushes only the zones that differ. It runs after every change of the
schedule (so a new window takes effect at once) and every RECONCILE_S seconds (so
windows start and end on time without anyone acting).
"""
import asyncio
import logging

from components import clients
from components.config import RECONCILE_S

log = logging.getLogger("irrigation_control.apply")


async def apply_modes():
    """Returns (modes wanted by the scheduler, zones whose field mode was changed)."""
    wanted, published = await asyncio.gather(clients.scheduler("modes"), clients.field_modes())   # in parallel
    changed = []
    for zone, mode in wanted["zones"].items():
        target = {"mode": mode["mode"], "until": mode["until"]}
        if published.get(zone) != target:
            await clients.set_field_mode(zone, **target)
            changed.append(zone)
    if changed:
        log.info("field modes updated: %s", {z: wanted["zones"][z]["mode"] for z in changed})
    return wanted["zones"], changed


async def reconcile_loop():
    while True:
        try:
            await apply_modes()
        except Exception as exc:      # a lower service not up yet: retry at the next round
            log.warning("reconcile failed: %s", getattr(exc, "detail", exc))
        await asyncio.sleep(RECONCILE_S)
