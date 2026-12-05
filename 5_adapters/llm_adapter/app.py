"""LLM adapter: one chat API in front of the language model, so no other service knows
where it runs or which protocol it speaks.

  POST /chat   the conversation so far and the tools the model may use: the model's answer,
               its text and/or the tools it wants to call

The model is reached at LLM_BASE_URL with the protocol LLM_API names:
  openai      POST {LLM_BASE_URL}/chat/completions   (OpenAI-compatible servers)
  anthropic   POST {LLM_BASE_URL}/messages           (Anthropic-compatible servers)
LLM_MODEL picks the model; left empty, the first one GET {LLM_BASE_URL}/models lists is used
(fine for a server that serves one model). LLM_API_KEY is sent if set (a local server needs none).
LLM_TEMPERATURE, if set, is sent with every request (lower: steadier, more predictable answers).
Without LLM_BASE_URL every route but /health answers 503.

The conversation travels in one format, whatever the protocol:
  {"role": "user", "content": "text"}
  {"role": "assistant", "content": "text or null", "tool_calls": [{"id", "name", "arguments": {}}]}
  {"role": "tool", "tool_call_id": "...", "content": "the tool's result, as text"}

Env: LLM_BASE_URL, LLM_API, LLM_MODEL, LLM_API_KEY, LLM_TEMPERATURE, LLM_MAX_TOKENS, LLM_TIMEOUT_S,
PORT, JWT_SECRET. API docs: http://localhost:5530/docs
"""
import json
import logging
import os
import time
import uuid
from contextlib import asynccontextmanager
from typing import Literal, Optional

import httpx
import uvicorn
from fastapi import Depends, FastAPI, HTTPException
from pydantic import BaseModel, Field

from common.auth import require_service
from common.tokens import secret

PORT = int(os.environ.get("PORT", 5530))
BASE_URL = os.environ.get("LLM_BASE_URL", "").strip().rstrip("/")
API = os.environ.get("LLM_API", "openai").strip().lower()
MODEL = os.environ.get("LLM_MODEL", "").strip()
API_KEY = os.environ.get("LLM_API_KEY", "").strip()
TEMPERATURE = os.environ.get("LLM_TEMPERATURE", "").strip()   # empty: the server's default
MAX_TOKENS = int(os.environ.get("LLM_MAX_TOKENS", 4096))      # the Anthropic protocol requires one
TIMEOUT_S = float(os.environ.get("LLM_TIMEOUT_S", 300))       # a local model can be slow
MODEL_CACHE_S = 60          # how long the model found at /models is used before asking again

log = logging.getLogger("llm_adapter")
client = httpx.AsyncClient(timeout=TIMEOUT_S)
found = {"model": None, "at": 0.0}     # the model /models gave, when LLM_MODEL is empty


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


# ---- the model server
def _headers():
    if API == "anthropic":
        return {"anthropic-version": "2023-06-01"} | ({"x-api-key": API_KEY} if API_KEY else {})
    return {"Authorization": f"Bearer {API_KEY}"} if API_KEY else {}


async def _request(method, path, body=None):
    if not BASE_URL:
        raise HTTPException(503, "no LLM is configured (LLM_BASE_URL is empty)")
    try:
        resp = await client.request(method, f"{BASE_URL}{path}", json=body, headers=_headers())
    except httpx.TimeoutException:
        raise HTTPException(504, f"the LLM did not answer within {TIMEOUT_S:.0f} s")
    except httpx.HTTPError as exc:
        raise HTTPException(502, f"LLM not reachable at {BASE_URL} ({type(exc).__name__})")
    if resp.status_code >= 400:
        raise HTTPException(502, f"LLM error {resp.status_code}: {resp.text[:300]}")
    try:
        return resp.json()
    except ValueError:
        raise HTTPException(502, f"LLM answered with no JSON: {resp.text[:300]}")


async def model():
    """LLM_MODEL, or else the first model the server lists (asked again every MODEL_CACHE_S)."""
    if MODEL:
        return MODEL
    if found["model"] is None or time.monotonic() - found["at"] > MODEL_CACHE_S:
        models = (await _request("GET", "/models")).get("data") or []
        if not models:
            raise HTTPException(502, "the LLM server lists no model: set LLM_MODEL")
        if found["model"] != models[0]["id"]:
            log.info("model: %s (the first of %d listed)", models[0]["id"], len(models))
        found.update(model=models[0]["id"], at=time.monotonic())
    return found["model"]


# ---- OpenAI protocol
def _to_openai(chat):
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


def _from_openai(answer):
    message = answer["choices"][0]["message"]
    calls = [{"id": c.get("id") or uuid.uuid4().hex[:12], "name": c["function"]["name"],
              "arguments": _arguments(c["function"].get("arguments"))} for c in message.get("tool_calls") or []]
    return message.get("content"), calls


# ---- Anthropic protocol
def _to_anthropic(chat):
    messages = []
    for m in chat.messages:
        if m.role == "assistant":
            blocks = ([{"type": "text", "text": m.content}] if m.content else []) + [
                {"type": "tool_use", "id": c.id, "name": c.name, "input": c.arguments} for c in m.tool_calls or []]
            role = "assistant"
        elif m.role == "tool":      # tool results go back in a user message
            blocks, role = [{"type": "tool_result", "tool_use_id": m.tool_call_id, "content": m.content or ""}], "user"
        else:
            blocks, role = [{"type": "text", "text": m.content or ""}], "user"
        if messages and messages[-1]["role"] == role:       # the roles must alternate: merge
            messages[-1]["content"] += blocks
        else:
            messages.append({"role": role, "content": blocks})
    tools = [{"name": t.name, "description": t.description, "input_schema": t.parameters} for t in chat.tools]
    return {"max_tokens": MAX_TOKENS, "messages": messages,
            **({"system": chat.system} if chat.system else {}), **({"tools": tools} if tools else {})}


def _from_anthropic(answer):
    blocks = answer.get("content") or []
    text = "".join(b["text"] for b in blocks if b.get("type") == "text")
    calls = [{"id": b["id"], "name": b["name"], "arguments": b.get("input") or {}}
             for b in blocks if b.get("type") == "tool_use"]
    return text, calls


PROTOCOLS = {"openai": ("/chat/completions", _to_openai, _from_openai),
             "anthropic": ("/messages", _to_anthropic, _from_anthropic)}


# ---- API
@asynccontextmanager
async def lifespan(_app):
    yield
    await client.aclose()


app = FastAPI(title="LLM adapter",
              description="One chat API (text + tool calls) in front of an OpenAI- or Anthropic-compatible LLM "
                          "server. Every route except /health needs a service token.",
              lifespan=lifespan)


@app.get("/health")
def health():
    return {"status": "ok", "configured": bool(BASE_URL), "api": API, "base_url": BASE_URL or None,
            "model": MODEL or found["model"], "temperature": float(TEMPERATURE) if TEMPERATURE else None}


@app.post("/chat", dependencies=[Depends(require_service)])
async def chat(body: Chat):
    """Ask the model for its next step. Returns {text, tool_calls, model}: tool_calls (each
    {id, name, arguments}) are the tools it wants to call before answering; when it has none,
    text is its answer."""
    path, to_protocol, from_protocol = PROTOCOLS[API]
    name = await model()
    started = time.monotonic()
    options = {"temperature": float(TEMPERATURE)} if TEMPERATURE else {}
    answer = await _request("POST", path, {"model": name, **options, **to_protocol(body)})
    try:
        text, calls = from_protocol(answer)
    except (KeyError, IndexError, TypeError) as exc:
        raise HTTPException(502, f"unexpected LLM answer ({type(exc).__name__}: {exc}): {json.dumps(answer)[:300]}")
    log.info("%s: %d message(s), %d tool(s) -> %s in %.1f s", name, len(body.messages), len(body.tools),
             ", ".join(c["name"] for c in calls) or f"text ({len(text or '')} chars)", time.monotonic() - started)
    return {"text": (text or "").strip() or None, "tool_calls": calls, "model": name}


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    secret()    # fail at startup, not at the first request, if JWT_SECRET is missing
    if API not in PROTOCOLS:
        raise SystemExit(f"LLM_API must be one of {', '.join(PROTOCOLS)}, not '{API}'")
    if not BASE_URL:
        log.warning("LLM_BASE_URL is empty: the assistant cannot answer")
    else:
        log.info("LLM: %s protocol at %s, model %s", API, BASE_URL, MODEL or "(the first one listed)")
    uvicorn.run(app, host="0.0.0.0", port=PORT)
