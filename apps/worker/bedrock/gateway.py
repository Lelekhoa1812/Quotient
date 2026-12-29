# Motivation vs Logic
# Motivation: NVIDIA NIM's free picture models can all be down at once (Super VL 503, Nano Omni timing out), which
# fails every video meeting. The owner runs FreeRouter, a local OpenAI-compatible gateway over other free tiers,
# and allowed it on 29 December 2026 as the last picture reader on local runs.
# Logic: NIM stays first. When it cannot read a frame, the frame goes to FreeRouter's fr-vision alias, and NIM is
# skipped for a few minutes so a dead host is not retried frame by frame. Staging never uses it.

from __future__ import annotations

import os
import threading
import time

from bedrock.chat import ChatTransport
from errors import NotInvocable

DEFAULT_URL = "http://127.0.0.1:3301/v1"
VISION_MODEL = "fr-vision"
NIM_RETRY_AFTER_SECONDS = 300


def frame_gateway() -> ChatTransport | None:
    """The local gateway, or None when this run is not local or has no gateway key."""
    key = os.environ.get("FREE_ROUTER_LOCAL_API_KEY", "").strip()
    if not key or os.environ.get("QUOTIENT_ENVIRONMENT", "").strip().lower() != "local":
        return None
    url = os.environ.get("QUOTIENT_FREEROUTER_URL", "").strip() or DEFAULT_URL
    return ChatTransport(name="freerouter", base_url=url, keys=[key])


class FrameFallback:
    """respond(request) for frame reading: the primary picture model, then the gateway. Counts the gateway's frames."""

    def __init__(self, primary, gateway):
        self.primary, self.gateway = primary, gateway
        self.served = 0
        self._skip_primary_until = 0.0
        self._lock = threading.Lock()

    def respond(self, request: dict, should_stop=None) -> dict:
        extra = {"should_stop": should_stop} if should_stop is not None else {}
        if time.monotonic() >= self._skip_primary_until:
            try:
                return self.primary.respond({**request, "fallback_models": []}, **extra)
            except (NotInvocable, TimeoutError):
                self._skip_primary_until = time.monotonic() + NIM_RETRY_AFTER_SECONDS
        routed = {**request, "model": VISION_MODEL, "fallback_models": []}
        try:
            result = self.gateway.respond(routed, **extra)
        except NotInvocable:
            # One busy upstream behind the gateway must not fail the whole meeting.
            result = self.gateway.respond(routed, **extra)
        with self._lock:
            self.served += 1
        return result
