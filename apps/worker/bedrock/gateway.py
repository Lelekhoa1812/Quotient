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
from errors import AnalysisCancelled, NotInvocable

DEFAULT_URL = "http://127.0.0.1:3301/v1"
VISION_MODEL = "fr-vision"
NIM_RETRY_AFTER_SECONDS = 300
# The gateway answers "no eligible upstream" while its free tiers cool down, so wait and ask again, a few at a time.
BACKOFF_SECONDS = (15, 30, 60)
CONCURRENT_READS = 2
GIVE_UP_AFTER = 3


class FrameUnread(RuntimeError):
    """One frame the gateway could not read. The frame reader counts it and carries on."""


def _pause(seconds: float, should_stop) -> None:
    until = time.monotonic() + seconds
    while time.monotonic() < until:
        if should_stop is not None and should_stop():
            raise AnalysisCancelled()
        time.sleep(0.2)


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
        self._slots = threading.BoundedSemaphore(CONCURRENT_READS)
        self._failed_in_a_row = 0

    def respond(self, request: dict, should_stop=None) -> dict:
        extra = {"should_stop": should_stop} if should_stop is not None else {}
        if time.monotonic() >= self._skip_primary_until:
            try:
                return self.primary.respond({**request, "fallback_models": []}, **extra)
            except (NotInvocable, TimeoutError):
                self._skip_primary_until = time.monotonic() + NIM_RETRY_AFTER_SECONDS
        routed = {**request, "model": VISION_MODEL, "fallback_models": []}
        with self._slots:
            return self._ask_gateway(routed, should_stop, extra)

    def _ask_gateway(self, routed: dict, should_stop, extra: dict) -> dict:
        if self._failed_in_a_row >= GIVE_UP_AFTER:
            raise FrameUnread("the gateway stopped answering")
        for wait in (*BACKOFF_SECONDS, None):
            try:
                result = self.gateway.respond(routed, **extra)
            except NotInvocable as error:
                if wait is not None:
                    _pause(wait, should_stop)
                    continue
                with self._lock:
                    self._failed_in_a_row += 1
                    # Bugs vs Fixes
                    # Bug: One frame the gateway could not read failed the whole meeting, after it had read many others.
                    # Fix: Skip and count that frame. Only a gateway that never answered means no picture model at all.
                    if self.served:
                        raise FrameUnread("the gateway did not read this frame") from error
                raise
            with self._lock:
                self.served += 1
                self._failed_in_a_row = 0
            return result
