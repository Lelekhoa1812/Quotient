# Motivation vs Logic
# Motivation: OpenRouter's free Nemotron 3.5 Super VL route is the fast text model. The latest vision
# probe returned HTTP 503 on keys 1-7, so frames fall back to Particle.
# Bugs vs Fixes
# Bug: The header still claimed Super VL vision was up after that 503 result.
# Fix: Name the latest vision HTTP 503 and the Particle frame fallback.
# Logic: Load OPEN_ROUTER_API_KEY_1..9 and call the OpenAI-compatible OpenRouter host with the
# required referer headers.

from __future__ import annotations

from bedrock.chat import ChatTransport, numbered_keys

BASE_URL = "https://openrouter.ai/api/v1"
HEADERS = {"HTTP-Referer": "https://quotient.local", "X-Title": "Quotient"}


def load_keys() -> list[str]:
    return numbered_keys("OPEN_ROUTER_API_KEY_", "OPEN_ROUTER_API_KEYS")


def available() -> bool:
    return bool(load_keys())


def OpenRouterTransport(keys: list[str] | None = None, opener=None) -> ChatTransport:
    return ChatTransport(
        name="openrouter",
        base_url=BASE_URL,
        keys=keys,
        load=load_keys,
        extra_headers=HEADERS,
        thinking_style="openrouter",
        opener=opener,
    )
