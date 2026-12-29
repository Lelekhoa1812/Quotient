# Motivation vs Logic
# Motivation: Groq and OpenRouter speak the same OpenAI chat-completions contract as NIM, but they need
# their own keys, hosts, and a User-Agent (Groq's edge rejects urllib's default). Copying NimTransport
# would drift. One ChatTransport serves every OpenAI-compatible host.
# Logic: Load numbered keys, pace and rotate them, POST /chat/completions, reuse NIM's schema strip and
# response parse, and convert Bedrock-style input_image blocks into image_url parts so frame reading
# can run on a vision model.

from __future__ import annotations

import json
import os
import random
import re
import sys
import threading
import time
import urllib.error
import urllib.request
from collections import deque

from bedrock.nim import parse_response, strip_keywords
from bedrock.wire import _open_http
from errors import AnalysisCancelled, NotInvocable

REQUEST_TIMEOUT_SECONDS = 180
MAX_DISPATCHES = 7
PER_KEY_PER_MINUTE = 25
COOLDOWN_DEFAULT_SECONDS = 30
MAX_WAIT_SECONDS = 420
USER_AGENT = "Quotient/1.0"
_SCHEMA_STRIP = frozenset({"uniqueItems", "$schema", "$id", "title"})


class ChatUnavailable(RuntimeError):
    """No key is configured for this chat provider."""


def numbered_keys(prefix: str, extra: str | None = None) -> list[str]:
    keys: list[str] = []
    if extra:
        joined = os.environ.get(extra, "")
        keys.extend(part.strip() for part in re.split(r"[,\s]+", joined) if part.strip())
    for index in range(1, 10):
        value = os.environ.get(f"{prefix}{index}", "").strip()
        if value:
            keys.append(value)
    seen: list[str] = []
    for key in keys:
        if key not in seen:
            seen.append(key)
    return seen


def _text_and_images(contents: object) -> tuple[str, list[str]]:
    texts: list[str] = []
    images: list[str] = []
    for item in contents or []:
        if isinstance(item, str):
            texts.append(item)
            continue
        if not isinstance(item, dict):
            continue
        text = item.get("text")
        if isinstance(text, str):
            texts.append(text)
        url = item.get("image_url")
        if isinstance(url, str) and url:
            images.append(url)
        elif isinstance(url, dict) and isinstance(url.get("url"), str):
            images.append(url["url"])
    return "\n".join(texts), images


def build_chat_body(request: dict, model: str, *, response_format: str, thinking_style: str) -> dict:
    """Chat-completions body. thinking_style: 'none', 'groq', or 'openrouter'."""
    system, messages = [], []
    for message in request.get("input") or []:
        if not isinstance(message, dict):
            continue
        text, images = _text_and_images(message.get("content"))
        if not text and not images:
            continue
        role = message.get("role")
        if role == "system":
            if text:
                system.append(text)
            continue
        if role not in {"user", "assistant"}:
            continue
        if images:
            parts: list[dict] = []
            if text:
                parts.append({"type": "text", "text": text})
            for url in images:
                parts.append({"type": "image_url", "image_url": {"url": url}})
            messages.append({"role": role, "content": parts})
        else:
            messages.append({"role": role, "content": text})
    if system:
        messages.insert(0, {"role": "system", "content": "\n\n".join(system)})
    body: dict = {
        "model": model,
        "messages": messages,
        "max_tokens": int(request.get("max_output_tokens") or 16384),
        "temperature": 0.2,
        "stream": False,
    }
    if thinking_style == "groq":
        body["reasoning_effort"] = "low" if request.get("thinking") is False else "medium"
    # Bugs vs Fixes
    # Bug: OpenRouter Super VL kept reasoning on, so a short budget spent the tokens on reasoning and left content empty.
    # Fix: Honour the plan's thinking flag with OpenRouter's reasoning.enabled switch.
    if thinking_style == "openrouter" and request.get("thinking") is False:
        body["reasoning"] = {"enabled": False}
    elif thinking_style == "openrouter" and request.get("thinking") is True:
        body["reasoning"] = {"enabled": True}
    tools = request.get("tools")
    if isinstance(tools, list) and tools:
        body["tools"] = [
            {
                "type": "function",
                "function": {
                    "name": tool["name"],
                    "description": tool.get("description") or "",
                    "parameters": tool.get("parameters") or {"type": "object", "properties": {}},
                },
            }
            for tool in tools
            if isinstance(tool, dict) and isinstance(tool.get("name"), str)
        ]
        body["tool_choice"] = "auto"
    fmt = (request.get("text") or {}).get("format") if isinstance(request.get("text"), dict) else None
    if isinstance(fmt, dict) and fmt.get("type") == "json_schema" and isinstance(fmt.get("schema"), dict) and not body.get("tools"):
        if response_format == "schema":
            body["response_format"] = {
                "type": "json_schema",
                "json_schema": {
                    "name": str(fmt.get("name") or "schema").replace(".", "_"),
                    "schema": strip_keywords(fmt["schema"], _SCHEMA_STRIP),
                    "strict": True,
                },
            }
        elif response_format == "object":
            body["response_format"] = {"type": "json_object"}
    return body


class _Retry(Exception):
    def __init__(self, kind: str, detail: str = "", cooldown: float = 0.0):
        super().__init__(detail)
        self.kind = kind
        self.detail = detail
        self.cooldown = cooldown

    def is_passing(self) -> bool:
        """A busy or unreachable host, as opposed to a refused key, model or request."""
        return self.detail == "HTTP 503" or (self.kind == "key" and self.detail != "HTTP 402")


class _State:
    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.reset()

    def reset(self) -> None:
        self.sent: dict[str, deque] = {}
        self.cooldown: dict[tuple[str, str], float] = {}
        self.invalid: set[str] = set()
        self.dead_models: dict[str, float] = {}

    def wait_for(self, key: str, deadline: float, should_stop=None, model: str = "") -> bool:
        # Bugs vs Fixes
        # Bug: A 429 cooldown is recorded, but the next send ignores it, and a full per-key window sleeps until the minute rolls over so cancel is ignored.
        # Fix: Wait out the key cooldown and the per-key window, polling the stop flag, and raise AnalysisCancelled as soon as the meeting is cancelled.
        while True:
            if should_stop is not None and should_stop():
                raise AnalysisCancelled()
            with self.lock:
                window = self.sent.setdefault(key, deque())
                now = time.monotonic()
                while window and now - window[0] > 60:
                    window.popleft()
                cool = self.cooldown.get((key, model), 0) if model else 0
                if cool > now:
                    wait = cool - now + 0.05
                elif len(window) < PER_KEY_PER_MINUTE:
                    window.append(now)
                    return True
                else:
                    wait = 60 - (now - window[0]) + 0.05
            if time.monotonic() + wait > deadline:
                return False
            time.sleep(min(wait, 0.05))


class ChatTransport:
    """respond(request) like NimTransport, for one OpenAI-compatible host."""

    def __init__(
        self,
        *,
        name: str,
        base_url: str,
        keys: list[str] | None = None,
        load=None,
        extra_headers: dict | None = None,
        thinking_style: str = "none",
        opener=None,
    ):
        self.name = name
        self.base_url = base_url.rstrip("/")
        self._keys = keys
        self._load = load
        self.extra_headers = extra_headers or {}
        self.thinking_style = thinking_style
        self._opener = opener
        self._state = _State()
        self.attempts: list[dict] = []

    def keys(self) -> list[str]:
        keys = self._keys if self._keys is not None else (self._load() if self._load else [])
        if not keys:
            raise ChatUnavailable(f"No {self.name} key is configured.")
        return keys

    def respond(self, request: dict, should_stop=None) -> dict:
        keys = self.keys()
        models = [str(request.get("model") or "")] + [m for m in (request.get("fallback_models") or []) if m]
        models = [m for i, m in enumerate(models) if m and m not in models[:i]]
        if not models:
            raise NotInvocable("", "no-model")
        dispatched = 0
        last = "no attempt"
        passing = False
        now = time.monotonic()
        ordered = sorted(models, key=lambda m: 1 if self._state.dead_models.get(m, 0) > now else 0)
        for model in ordered:
            # Bugs vs Fixes
            # Bug: A 429 burst that lasts past the shared wait budget fails the call as rate limited, and a 429 primary can expire the fallback's wait.
            # Fix: Wait up to ten minutes, and give each model its own wait window.
            deadline = time.monotonic() + MAX_WAIT_SECONDS + REQUEST_TIMEOUT_SECONDS
            fmt = "schema"
            queue = self._rank(keys, model)
            tried = 0
            reshaped = 0
            while queue and dispatched < MAX_DISPATCHES and tried < 3:
                key = queue.pop(0)
                if should_stop is not None and should_stop():
                    raise AnalysisCancelled()
                if not self._state.wait_for(key, deadline, should_stop, model):
                    last = "rate limited"
                    passing = True
                    continue
                dispatched += 1
                tried += 1
                body = build_chat_body(request, model, response_format=fmt, thinking_style=self.thinking_style)
                try:
                    return self._post(key, model, body, should_stop)
                except _Retry as retry:
                    last = f"{model}: {retry.detail or retry.kind}"
                    self.attempts.append({"model": model, "kind": retry.kind, "detail": retry.detail})
                    passing = passing or retry.is_passing()
                    if retry.kind == "invalid":
                        self._state.invalid.add(key)
                    elif retry.kind == "key":
                        # Bugs vs Fixes
                        # Bug: A 429 cools the key and drops it from the queue, so one free-host 429 exhausts the call.
                        # Fix: Requeue the key and keep trying until the deadline. A 429 does not consume the dispatch budget.
                        with self._state.lock:
                            self._state.cooldown[(key, model)] = time.monotonic() + (retry.cooldown or COOLDOWN_DEFAULT_SECONDS)
                        queue.append(key)
                        if "429" in (retry.detail or ""):
                            dispatched -= 1
                            tried -= 1
                    elif retry.kind == "schema" and reshaped < 2:
                        reshaped += 1
                        fmt = "object"
                        queue.insert(0, key)
                        tried -= 1
                    elif retry.kind in {"model", "schema"}:
                        with self._state.lock:
                            self._state.dead_models[model] = time.monotonic() + 120
                        break
        raise NotInvocable(models[0], f"{self.name}-exhausted: {last[:200]}", passing=passing)

    def _rank(self, keys: list[str], model: str) -> list[str]:
        now = time.monotonic()
        live = [k for k in keys if k not in self._state.invalid]
        random.shuffle(live)
        ready = [k for k in live if self._state.cooldown.get((k, model), 0) <= now]
        cooling = [k for k in live if k not in ready]
        return ready + cooling

    def _post(self, key: str, model: str, body: dict, should_stop=None) -> dict:
        raw = json.dumps(body).encode()
        headers = {
            "authorization": f"Bearer {key}",
            "content-type": "application/json",
            "accept": "application/json",
            "user-agent": USER_AGENT,
            **self.extra_headers,
        }
        request = urllib.request.Request(f"{self.base_url}/chat/completions", data=raw, method="POST", headers=headers)
        started = time.perf_counter()
        try:
            if self._opener is not None:
                status, payload = self._opener(request)
            else:
                status, payload = _open_http(request, REQUEST_TIMEOUT_SECONDS, should_stop)
        except urllib.error.HTTPError as exc:
            status, payload = exc.code, exc.read()
        except (urllib.error.URLError, TimeoutError, OSError, ConnectionError) as exc:
            raise _Retry("key", f"transport {type(exc).__name__}") from exc
        elapsed = int((time.perf_counter() - started) * 1000)
        if status >= 400:
            print(f"{self.name} call: {model} HTTP {status} {elapsed / 1000:.0f}s", file=sys.stderr, flush=True)
            raise self._classify(status, payload)
        try:
            data = json.loads(payload)
        except ValueError as exc:
            raise _Retry("key", "unreadable reply") from exc
        result = parse_response(data)
        if not result["output_text"] and not result["tool_calls"]:
            raise _Retry("model", f"empty reply ({result.get('finish_reason') or 'no reason'})")
        # Bugs vs Fixes
        # Bug: Cancel can land after a chat reply is parsed, and that reply is still returned.
        # Fix: Stop before the parsed reply leaves _post() if the meeting is already cancelled.
        if should_stop is not None and should_stop():
            raise AnalysisCancelled()
        return result

    @staticmethod
    def _classify(status: int, payload: bytes) -> _Retry:
        text = payload.decode("utf-8", "replace") if isinstance(payload, (bytes, bytearray)) else str(payload)
        lowered = text.lower()
        if "restricted" in lowered or "invalid api key" in lowered:
            return _Retry("invalid", f"HTTP {status}")
        if status in {400, 422}:
            if "response_format" in lowered or "json_schema" in lowered or "schema" in lowered:
                return _Retry("schema", "format rejected")
            return _Retry("model", f"HTTP {status}")
        if status in {401, 403}:
            return _Retry("invalid", f"HTTP {status}")
        if status == 402:
            return _Retry("key", "HTTP 402", cooldown=120)
        if status in {404, 410, 413}:
            return _Retry("model", f"HTTP {status}")
        if status == 429:
            return _Retry("key", "HTTP 429", cooldown=COOLDOWN_DEFAULT_SECONDS)
        if status in {408, 425, 503}:
            return _Retry("model" if status == 503 else "key", f"HTTP {status}")
        return _Retry("key", f"HTTP {status}", cooldown=10)
