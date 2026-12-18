"""LLM adapter: one chat API in front of the language model, so no other service knows
where it runs.

  POST /chat     the conversation so far and the tools the model may use: the model's answer,
                 its text and/or the tools it wants to call (service token)
  GET  /config   how the adapter is configured (no secrets)

The model is reached at LLM_BASE_URL with the OpenAI protocol (POST {LLM_BASE_URL}/chat/completions),
which local servers and most cloud APIs speak. LLM_MODEL picks the model; left empty, the first
one GET {LLM_BASE_URL}/models lists is used (asked once: restart the adapter after changing the
server's model). LLM_API_KEY is sent if set (a local server needs none). LLM_TEMPERATURE and
LLM_REASONING_EFFORT (how hard a reasoning model thinks: e.g. none, low, high) are sent if set.
Without LLM_BASE_URL, /chat answers 503.

The conversation travels in one format:
  {"role": "user", "content": "text"}
  {"role": "assistant", "content": "text or null", "tool_calls": [{"id", "name", "arguments": {}}]}
  {"role": "tool", "tool_call_id": "...", "content": "the tool's result, as text"}

API docs: http://localhost:5530/docs
"""
import json
import logging
import os
import time
import uuid
from typing import Literal, Optional

import httpx
from fastapi import Body, Depends, HTTPException
from pydantic import BaseModel, Field

from common.auth import require_service
from common.service import create_app, example, run

PORT = 5530
TIMEOUT_S = 300             # a local model can be slow
BASE_URL = os.environ.get("LLM_BASE_URL", "").strip().rstrip("/")
MODEL = os.environ.get("LLM_MODEL", "").strip()
API_KEY = os.environ.get("LLM_API_KEY", "").strip()
TEMPERATURE = os.environ.get("LLM_TEMPERATURE", "").strip()           # empty: the server's default
EFFORT = os.environ.get("LLM_REASONING_EFFORT", "").strip().lower()   # empty: the server's default

log = logging.getLogger("llm_adapter")
client = httpx.AsyncClient(timeout=TIMEOUT_S, headers={"Authorization": f"Bearer {API_KEY}"} if API_KEY else {})
found = None                # the model /models gave, when LLM_MODEL is empty


# ---- the conversation, in our format
class ToolCall(BaseModel):
    id: str
    name: str
    arguments: dict = Field(default_factory=dict)


class Message(BaseModel):
    role: Literal["user", "assistant", "tool"]
    content: Optional[str] = None
    tool_calls: Optional[list[ToolCall]] = Field(None, description="assistant: the tools it called")
    tool_call_id: Optional[str] = Field(None, description="tool: the call this is the result of")


class Tool(BaseModel):
    name: str
    description: str = ""
    parameters: dict = Field(default_factory=lambda: {"type": "object", "properties": {}},
                             description="JSON Schema of the arguments (an MCP tool's inputSchema)")


class Chat(BaseModel):
    system: str = Field("", description="The instructions for the model")
    messages: list[Message] = Field(min_length=1)
    tools: list[Tool] = Field(default_factory=list)


class Answer(BaseModel):
    text: Optional[str] = Field(description="The answer in words; null when it only calls tools")
    tool_calls: list[ToolCall] = Field(description="The tools it wants called before answering")
    model: str


# ---- the model server
async def _request(method, path, body=None, timeout=TIMEOUT_S):
    if not BASE_URL:
        raise HTTPException(503, "no LLM is configured (LLM_BASE_URL is empty)")
    try:
        resp = await client.request(method, f"{BASE_URL}{path}", json=body, timeout=timeout)
    except httpx.TimeoutException:
        raise HTTPException(504, f"the LLM did not answer within {timeout} s")
    except httpx.HTTPError as exc:
        raise HTTPException(502, f"LLM not reachable at {BASE_URL} ({type(exc).__name__})")
    if resp.status_code >= 400:
        raise HTTPException(502, f"LLM error {resp.status_code}: {resp.text[:300]}")
    try:
        return resp.json()
    except ValueError:
        raise HTTPException(502, f"LLM answered with no JSON: {resp.text[:300]}")


async def model():
    """LLM_MODEL, or else the first model the server lists (asked once)."""
    global found
    if MODEL:
        return MODEL
    if found is None:
        models = (await _request("GET", "/models", timeout=10)).get("data") or []
        if not models:
            raise HTTPException(502, "the LLM server lists no model: set LLM_MODEL")
        found = models[0]["id"]
        log.info("model: %s (the first of %d listed)", found, len(models))
    return found


def to_openai(chat):
    messages = [{"role": "system", "content": chat.system}] if chat.system else []
    for m in chat.messages:
        if m.role == "assistant" and m.tool_calls:
            messages.append({"role": "assistant", "content": m.content, "tool_calls": [
                {"id": c.id, "type": "function", "function": {"name": c.name, "arguments": json.dumps(c.arguments)}}
                for c in m.tool_calls]})
        elif m.role == "tool":
            messages.append({"role": "tool", "tool_call_id": m.tool_call_id, "content": m.content or ""})
        else:
            messages.append({"role": m.role, "content": m.content or ""})
    tools = [{"type": "function", "function": t.model_dump()} for t in chat.tools]
    return {"messages": messages, **({"tools": tools} if tools else {})}


def _arguments(text):
    """A tool call's arguments arrive as JSON text: a model may write invalid JSON."""
    try:
        value = json.loads(text or "{}")
    except ValueError:
        return {"_invalid_json": text}
    return value if isinstance(value, dict) else {"_invalid_json": text}


def from_openai(answer):
    message = answer["choices"][0]["message"]
    calls = [{"id": c.get("id") or uuid.uuid4().hex[:12], "name": c["function"]["name"],
              "arguments": _arguments(c["function"].get("arguments"))} for c in message.get("tool_calls") or []]
    return message.get("content"), calls


# ---- API
DESCRIPTION = """\
**Adapter layer.** One chat API in front of the **LLM server** (any OpenAI-compatible server): it passes on
the conversation and the available tools, and returns the model's answer or the tools it wants to call.

**Called by:** **telegram_assistant** (PICO's conversations) and the **dashboard** (status menu).

**Access:** `/chat` needs a service token; `/config` is open."""

app = create_app(title="LLM adapter",
                 description=DESCRIPTION)


@app.get("/config", summary="Current configuration", responses=example({
    "configured": True, "base_url": "http://llm-server:8080/v1", "model": "qwen3-14b", "temperature": 1.0,
    "reasoning_effort": "low"}))
async def get_config():
    """The LLM server and the model in use; `model` is null when the server cannot be reached. Shown in the
    dashboard's status menu."""
    name = MODEL or found
    if not name and BASE_URL:
        try:
            name = await model()
        except HTTPException:
            name = None
    return {"configured": bool(BASE_URL), "base_url": BASE_URL or None, "model": name,
            "temperature": float(TEMPERATURE) if TEMPERATURE else None, "reasoning_effort": EFFORT or None}


# The examples in /docs: a question about zone 2, the tool call the model asks for, then its answer.
TOOL = {"name": "get_field_status", "description": "The current state of the field, or of one zone",
        "parameters": {"type": "object",
                       "properties": {"zone": {"type": "string", "enum": ["zone1", "zone2", "zone3"]}}}}
CALL = {"id": "call_8f2a1c", "name": "get_field_status", "arguments": {"zone": "zone2"}}
QUESTION = {"role": "user", "content": "How dry is zone 2?"}
SYSTEM = "You are PICO, the assistant of an irrigated field."
CHAT_EXAMPLES = {
    "question": {"summary": "A question, with the tools the model may use",
                 "value": {"system": SYSTEM, "messages": [QUESTION], "tools": [TOOL]}},
    "tool result": {"summary": "The same conversation, with the result of the tool it called", "value": {
        "system": SYSTEM, "tools": [TOOL], "messages": [
            QUESTION, {"role": "assistant", "content": None, "tool_calls": [CALL]},
            {"role": "tool", "tool_call_id": "call_8f2a1c",
             "content": '{"soil": {"median": 38.9}, "rain": "on", "decision": {"soil_threshold": 25.5}}'}]}},
}
ANSWERS = example(
    tool_call={"text": None, "tool_calls": [CALL], "model": "qwen3-14b"},
    answer={"text": "Zone 2 is at 38.9% soil moisture, above its 25.5% threshold, and it is raining: it does not "
                    "need water now.", "tool_calls": [], "model": "qwen3-14b"})


@app.post("/chat", summary="Ask the model", dependencies=[Depends(require_service)], responses=ANSWERS)
async def chat(body: Chat = Body(openapi_examples=CHAT_EXAMPLES)) -> Answer:
    """Sends the conversation and the tools; returns the model's answer, or the tool calls it wants first.
    telegram_assistant repeats it until the model answers in words."""
    name = await model()
    started = time.monotonic()
    options = ({"temperature": float(TEMPERATURE)} if TEMPERATURE else {}) | (
        {"reasoning_effort": EFFORT} if EFFORT else {})
    answer = await _request("POST", "/chat/completions", {"model": name, **options, **to_openai(body)})
    try:
        text, calls = from_openai(answer)
    except (KeyError, IndexError, TypeError) as exc:
        raise HTTPException(502, f"unexpected LLM answer ({type(exc).__name__}: {exc}): {json.dumps(answer)[:300]}")
    log.info("%s: %d message(s), %d tool(s) -> %s in %.1f s", name, len(body.messages), len(body.tools),
             ", ".join(c["name"] for c in calls) or f"text ({len(text or '')} chars)", time.monotonic() - started)
    return {"text": (text or "").strip() or None, "tool_calls": calls, "model": name}


if __name__ == "__main__":
    if not BASE_URL:
        log.warning("LLM_BASE_URL is empty: the assistant cannot answer")
    run(app, PORT)
