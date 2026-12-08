"""Gemini wrapper (google-genai SDK). The rest of the app only sees the neutral
types below, so swapping providers again means rewriting this file only.

Env: GEMINI_API_KEY (or GOOGLE_API_KEY). Model: config.LLM_MODEL, which defaults
to gemini-3.5-flash-lite and can be overridden with LLM_MODEL.

Neutral message format used by agent.py:
  {"role": "user", "content": str}
  {"role": "assistant", "content": str, "tool_calls": [ToolCall], "raw": <provider object>}
  {"role": "tool", "results": [{"id", "name", "content": dict}]}
"""
import logging
import os
import time
import uuid
from dataclasses import dataclass, field
from typing import Any

from google import genai
from google.genai import errors, types

from . import config

try:  # make sure .env is loaded even if config.py doesn't do it
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass

log = logging.getLogger("text2sql.llm")


@dataclass
class ToolCall:
    id: str
    name: str
    args: dict


@dataclass
class LLMResponse:
    text: str
    tool_calls: list = field(default_factory=list)
    raw: Any = None  # provider-native assistant message, replayed verbatim next turn


_client = None


def _model() -> str:
    return config.LLM_MODEL or os.getenv("LLM_MODEL") or "gemini-3.5-flash-lite"


def _api_key() -> str:
    for name in ("GEMINI_API_KEY", "GOOGLE_API_KEY", "LLM_API_KEY"):
        if os.environ.get(name):
            return os.environ[name]
    raise RuntimeError(
        "No Gemini API key found. Set GEMINI_API_KEY in .env "
        "(create one at https://aistudio.google.com/apikey)."
    )


REQUEST_TIMEOUT_S = 60
RETRY_STATUS = {429, 500, 502, 503, 504}
MAX_ATTEMPTS = 5


class LLMUnavailable(RuntimeError):
    """Gemini kept failing after retries (overloaded, rate limited, or timing out)."""


def client() -> genai.Client:
    global _client
    if _client is None:
        _client = genai.Client(
            api_key=_api_key(),
            http_options=types.HttpOptions(
                timeout=REQUEST_TIMEOUT_S * 1000,  # milliseconds
                retry_options=types.HttpRetryOptions(attempts=1),  # we handle retries below
            ),
        )
    return _client


def _to_contents(messages: list) -> list:
    out = []
    for m in messages:
        role = m["role"]
        if role == "user":
            out.append(types.Content(role="user", parts=[types.Part(text=m["content"])]))
        elif role == "assistant":
            if m.get("raw") is not None:
                # Replay Gemini's own message untouched: it carries thought
                # signatures that 2.5 models need during tool calling.
                out.append(m["raw"])
                continue
            parts = []
            if m.get("content"):
                parts.append(types.Part(text=m["content"]))
            for tc in m.get("tool_calls", []):
                parts.append(types.Part(function_call=types.FunctionCall(name=tc.name, args=tc.args)))
            if parts:
                out.append(types.Content(role="model", parts=parts))
        elif role == "tool":
            parts = [types.Part.from_function_response(name=r["name"], response=r["content"]) for r in m["results"]]
            out.append(types.Content(role="user", parts=parts))
    return out


def _tool_config(tools: list):
    if not tools:
        return None
    decls = [
        types.FunctionDeclaration(name=t["name"], description=t["description"], parameters_json_schema=t["input_schema"])
        for t in tools
    ]
    return [types.Tool(function_declarations=decls)]


def _parse(resp) -> LLMResponse:
    cands = getattr(resp, "candidates", None) or []
    content = cands[0].content if cands else None
    if content is None or not content.parts:
        reason = cands[0].finish_reason if cands else "no candidates"
        return LLMResponse(f"(The model returned no content; finish reason: {reason}.)", [], None)
    text, calls = [], []
    for p in content.parts:
        fc = getattr(p, "function_call", None)
        if fc:
            calls.append(ToolCall(getattr(fc, "id", None) or uuid.uuid4().hex[:8], fc.name, dict(fc.args or {})))
        elif getattr(p, "text", None) and not getattr(p, "thought", False):
            text.append(p.text)
    return LLMResponse("".join(text).strip(), calls, content)


def _generate(contents, config_obj):
    delay = 3.0
    for attempt in range(1, MAX_ATTEMPTS + 1):
        model = _model()
        started = time.perf_counter()
        log.info("Gemini request started (model=%s, attempt=%d/%d)", model, attempt, MAX_ATTEMPTS)
        try:
            response = client().models.generate_content(model=model, contents=contents, config=config_obj)
            log.info("Gemini request completed in %.1fs", time.perf_counter() - started)
            return response
        except Exception as e:
            code = getattr(e, "code", None) if isinstance(e, errors.APIError) else None
            timed_out = "timeout" in type(e).__name__.lower()
            retryable = code in RETRY_STATUS or timed_out
            if not retryable:
                raise
            if attempt == MAX_ATTEMPTS:
                what = f"HTTP {code}" if code else "a timeout"
                raise LLMUnavailable(
                    f"Gemini failed {MAX_ATTEMPTS} times in a row ({what}). It is usually temporary overload: "
                    f"wait a minute and retry, or set LLM_MODEL=gemini-3.5-flash-lite."
                ) from e
            reason = f"HTTP {code}" if code else "timeout"
            detail = (getattr(e, "message", None) or str(e)).replace("\n", " ")[:140]
            log.warning("Gemini %s (%s); retry %d/%d in %.0fs", reason, detail, attempt, MAX_ATTEMPTS - 1, delay)
            time.sleep(delay)
            delay = min(delay * 2, 30)


def chat(system: str, messages: list, tools: list, max_tokens: int = 8192) -> LLMResponse:
    # max_output_tokens includes Gemini's internal "thinking" tokens, so keep it generous.
    kwargs = dict(system_instruction=system, tools=_tool_config(tools), temperature=0, max_output_tokens=max_tokens)
    budget = getattr(config, "THINKING_BUDGET", None)  # optional: 0 disables, -1 dynamic
    if budget is not None:
        kwargs["thinking_config"] = types.ThinkingConfig(thinking_budget=budget)
    resp = _generate(_to_contents(messages), types.GenerateContentConfig(**kwargs))
    return _parse(resp)


def complete(prompt: str, max_tokens: int = 1024) -> str:
    """Single-turn text completion (used by schema.select_tables for big schemas)."""
    resp = _generate(prompt, types.GenerateContentConfig(temperature=0, max_output_tokens=max_tokens))
    return _parse(resp).text