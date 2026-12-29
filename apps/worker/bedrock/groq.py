# Motivation vs Logic
# Motivation: Groq's free GPT-OSS models answer in under a second and passed Quotient's strict schema
# probe on 28 December 2026, but several copied keys belong to restricted orgs.
# Logic: Load GROQ_API_KEY_1..9, skip restricted keys at runtime, and send a User-Agent Groq accepts.

from __future__ import annotations

from bedrock.chat import ChatTransport, numbered_keys

BASE_URL = "https://api.groq.com/openai/v1"


def load_keys() -> list[str]:
    return numbered_keys("GROQ_API_KEY_", "GROQ_API_KEYS")


def available() -> bool:
    return bool(load_keys())


def GroqTransport(keys: list[str] | None = None, opener=None) -> ChatTransport:
    return ChatTransport(
        name="groq",
        base_url=BASE_URL,
        keys=keys,
        load=load_keys,
        thinking_style="groq",
        opener=opener,
    )
