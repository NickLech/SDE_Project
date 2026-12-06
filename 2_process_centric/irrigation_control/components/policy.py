"""Command policy for schedules: who may do what, and which requests make sense.

The rules are in the command_policy service (3_business_logic): we describe the command
and enforce its decision, an HTTP error with its reason when the command is not allowed.
"""
from fastapi import HTTPException

from components import clients


async def check(action, user, request=None):
    """Ask command_policy about `action` (schedule.read, schedule.add, schedule.delete, rain.set) for the
    user, with the user's current role; returns the request as cleaned up by the policy."""
    decision = await clients.command_policy(action, user["role"], request or {})
    if not decision["allowed"]:
        raise HTTPException(decision["status"], decision["reason"])
    return decision["request"]
