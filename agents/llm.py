"""One wrapper for every LLM call in Perspecta.

Provider is picked from env vars so we can swap models without code changes:

    LLM_PROVIDER   anthropic | openai | gemini | mock   (optional; inferred from LLM_MODEL)
    LLM_MODEL      e.g. claude-sonnet-..., gpt-..., gemini-...
    LLM_API_KEY    the provider's key
    LLM_BASE_URL   optional, for OpenAI-compatible endpoints
    LLM_PRICE_IN   USD per 1M input tokens  (for cost tracking, default 0)
    LLM_PRICE_OUT  USD per 1M output tokens (default 0)

With no LLM_MODEL / LLM_API_KEY set, the "mock" provider is used: a deterministic
offline simulator (agents/mock_llm.py) so the whole pipeline runs without keys.
"""
from __future__ import annotations

import json
import os
import re
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Optional

import httpx

TIMEOUT_S = 60.0
RETRIES = 3


class LLMError(RuntimeError):
    pass


@dataclass
class Usage:
    """Token and cost tracker. Pass one per persona run to get per-persona totals."""

    input_tokens: int = 0
    output_tokens: int = 0
    cost_usd: float = 0.0
    calls: int = 0

    @property
    def tokens(self) -> int:
        return self.input_tokens + self.output_tokens

    def add(self, other: "LLMResponse") -> None:
        self.input_tokens += other.input_tokens
        self.output_tokens += other.output_tokens
        self.cost_usd += other.cost_usd
        self.calls += 1


@dataclass
class LLMResponse:
    text: str
    data: Optional[dict] = None
    input_tokens: int = 0
    output_tokens: int = 0
    cost_usd: float = 0.0
    raw: Any = field(default=None, repr=False)


# ---------------------------------------------------------------- config

def provider() -> str:
    p = os.getenv("LLM_PROVIDER", "").strip().lower()
    if p:
        return p
    model = os.getenv("LLM_MODEL", "").lower()
    if not model or not os.getenv("LLM_API_KEY"):
        return "mock"
    if model.startswith("claude"):
        return "anthropic"
    if model.startswith("gemini"):
        return "gemini"
    return "openai"


def _cost(inp: int, out: int) -> float:
    price_in = float(os.getenv("LLM_PRICE_IN", "0") or 0)
    price_out = float(os.getenv("LLM_PRICE_OUT", "0") or 0)
    return (inp * price_in + out * price_out) / 1_000_000


# ---------------------------------------------------------------- JSON helpers

def extract_json(text: str) -> dict:
    """Pull the first JSON object out of a model reply (handles ```json fences and chatter)."""
    if not text:
        raise ValueError("empty reply")
    cleaned = re.sub(r"```(?:json)?", "", text).strip()
    try:
        obj = json.loads(cleaned)
        if isinstance(obj, dict):
            return obj
    except json.JSONDecodeError:
        pass
    start = cleaned.find("{")
    if start == -1:
        raise ValueError("no JSON object in reply")
    depth = 0
    in_str = False
    esc = False
    for i in range(start, len(cleaned)):
        ch = cleaned[i]
        if in_str:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
            continue
        if ch == '"':
            in_str = True
        elif ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return json.loads(cleaned[start : i + 1])
    raise ValueError("unbalanced JSON object in reply")


# ---------------------------------------------------------------- mock provider

MockHandler = Callable[[str, list[dict], list[str], dict], str]
_mock_handler: Optional[MockHandler] = None


def set_mock_handler(handler: Optional[MockHandler]) -> None:
    """Override the offline simulator (used by tests)."""
    global _mock_handler
    _mock_handler = handler


def _call_mock(system: str, messages: list[dict], images: list[str], ctx: dict) -> LLMResponse:
    handler = _mock_handler
    if handler is None:
        from agents.mock_llm import default_handler

        handler = default_handler
    text = handler(system, messages, images, ctx)
    return LLMResponse(text=text, input_tokens=0, output_tokens=0, cost_usd=0.0)


# ---------------------------------------------------------------- real providers

def _post(url: str, headers: dict, body: dict) -> dict:
    last_err: Exception | None = None
    for attempt in range(RETRIES):
        try:
            r = httpx.post(url, headers=headers, json=body, timeout=TIMEOUT_S)
            if r.status_code in (429, 500, 502, 503, 504, 529):
                raise LLMError(f"HTTP {r.status_code}: {r.text[:300]}")
            if r.status_code >= 400:
                # Client errors (bad key, bad model) won't fix themselves: fail fast.
                raise LLMError(f"HTTP {r.status_code}: {r.text[:500]}")
            return r.json()
        except (httpx.HTTPError, LLMError) as e:
            last_err = e
            if isinstance(e, LLMError) and "HTTP 4" in str(e) and "HTTP 429" not in str(e):
                break
            time.sleep(2**attempt)
    raise LLMError(f"LLM call failed after retries: {last_err}")


def _call_anthropic(system, messages, images, temperature, max_tokens) -> LLMResponse:
    model = os.environ["LLM_MODEL"]
    msgs = []
    for i, m in enumerate(messages):
        content: list[dict] = []
        if i == len(messages) - 1 and m["role"] == "user":
            for img in images:
                content.append(
                    {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": img}}
                )
        content.append({"type": "text", "text": m["content"]})
        msgs.append({"role": m["role"], "content": content})
    body = {
        "model": model,
        "max_tokens": max_tokens,
        "temperature": temperature,
        "system": system,
        "messages": msgs,
    }
    data = _post(
        os.getenv("LLM_BASE_URL", "https://api.anthropic.com") + "/v1/messages",
        {
            "x-api-key": os.environ["LLM_API_KEY"],
            "anthropic-version": "2023-06-01",
            "content-type": "application/json",
        },
        body,
    )
    text = "".join(b.get("text", "") for b in data.get("content", []) if b.get("type") == "text")
    u = data.get("usage", {})
    inp, out = u.get("input_tokens", 0), u.get("output_tokens", 0)
    return LLMResponse(text=text, input_tokens=inp, output_tokens=out, cost_usd=_cost(inp, out), raw=data)


def _call_openai(system, messages, images, temperature, max_tokens, want_json) -> LLMResponse:
    model = os.environ["LLM_MODEL"]
    msgs: list[dict] = [{"role": "system", "content": system}]
    for i, m in enumerate(messages):
        if i == len(messages) - 1 and m["role"] == "user" and images:
            parts: list[dict] = [{"type": "text", "text": m["content"]}]
            for img in images:
                parts.append({"type": "image_url", "image_url": {"url": f"data:image/png;base64,{img}"}})
            msgs.append({"role": "user", "content": parts})
        else:
            msgs.append({"role": m["role"], "content": m["content"]})
    body: dict = {
        "model": model,
        "messages": msgs,
        "temperature": temperature,
        "max_completion_tokens": max_tokens,
    }
    if want_json:
        body["response_format"] = {"type": "json_object"}
    data = _post(
        os.getenv("LLM_BASE_URL", "https://api.openai.com/v1") + "/chat/completions",
        {"Authorization": f"Bearer {os.environ['LLM_API_KEY']}", "Content-Type": "application/json"},
        body,
    )
    text = data["choices"][0]["message"].get("content") or ""
    u = data.get("usage", {})
    inp, out = u.get("prompt_tokens", 0), u.get("completion_tokens", 0)
    return LLMResponse(text=text, input_tokens=inp, output_tokens=out, cost_usd=_cost(inp, out), raw=data)


def _call_gemini(system, messages, images, temperature, max_tokens, want_json) -> LLMResponse:
    model = os.environ["LLM_MODEL"]
    contents = []
    for i, m in enumerate(messages):
        parts: list[dict] = [{"text": m["content"]}]
        if i == len(messages) - 1 and m["role"] == "user":
            for img in images:
                parts.append({"inline_data": {"mime_type": "image/png", "data": img}})
        contents.append({"role": "model" if m["role"] == "assistant" else "user", "parts": parts})
    gen: dict = {"temperature": temperature, "maxOutputTokens": max_tokens}
    if want_json:
        gen["responseMimeType"] = "application/json"
    body = {"systemInstruction": {"parts": [{"text": system}]}, "contents": contents, "generationConfig": gen}
    base = os.getenv("LLM_BASE_URL", "https://generativelanguage.googleapis.com/v1beta")
    data = _post(
        f"{base}/models/{model}:generateContent",
        {"x-goog-api-key": os.environ["LLM_API_KEY"], "Content-Type": "application/json"},
        body,
    )
    cands = data.get("candidates") or [{}]
    text = "".join(p.get("text", "") for p in cands[0].get("content", {}).get("parts", []))
    u = data.get("usageMetadata", {})
    inp, out = u.get("promptTokenCount", 0), u.get("candidatesTokenCount", 0)
    return LLMResponse(text=text, input_tokens=inp, output_tokens=out, cost_usd=_cost(inp, out), raw=data)


# ---------------------------------------------------------------- public API

def call_llm(
    system: str,
    messages: list[dict],
    images: Optional[list[str]] = None,
    json_schema: Optional[dict] = None,
    temperature: float = 0.0,
    max_tokens: int = 1024,
    usage: Optional[Usage] = None,
    mock_context: Optional[dict] = None,
) -> LLMResponse:
    """Call the configured LLM.

    messages: [{"role": "user"|"assistant", "content": str}, ...]
    images:   base64 PNGs attached to the last user message
    json_schema: if given, the model is told to reply with one JSON object matching it,
                 and the parsed dict is returned in response.data (raises ValueError if unparsable)
    usage:    optional Usage tracker to accumulate tokens/cost into
    mock_context: extra info only the offline mock provider uses
    """
    images = images or []
    if json_schema is not None:
        system = (
            system
            + "\n\nReply with ONLY one JSON object, no markdown, matching this JSON schema:\n"
            + json.dumps(json_schema)
        )
    p = provider()
    if p == "mock":
        resp = _call_mock(system, messages, images, mock_context or {})
    elif p == "anthropic":
        resp = _call_anthropic(system, messages, images, temperature, max_tokens)
    elif p == "openai":
        resp = _call_openai(system, messages, images, temperature, max_tokens, json_schema is not None)
    elif p == "gemini":
        resp = _call_gemini(system, messages, images, temperature, max_tokens, json_schema is not None)
    else:
        raise LLMError(f"Unknown LLM_PROVIDER '{p}'")
    if usage is not None:
        usage.add(resp)
    if json_schema is not None:
        resp.data = extract_json(resp.text)
    return resp
