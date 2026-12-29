"""Motivation vs Logic

Motivation: A stolen or looping integration key can flood tools/call, resources/read and /v1
without a per-subject ceiling. A long meeting pages read_graph at 50 rows, so
one open of an 80-minute recording already spends about 60 tools/call.
Logic: Count requests per subject in a one-minute window. QUOTIENT_RATE_LIMIT
sets the ceiling; unset means 600, enough for several long-meeting opens.
Zero disables the check.
"""

from __future__ import annotations

import threading
import time
from collections import defaultdict, deque
from collections.abc import Mapping


class RateLimit:
    def __init__(self, env: Mapping[str, str] | None = None) -> None:
        raw = "" if env is None else str(env.get("QUOTIENT_RATE_LIMIT", "")).strip()
        if raw == "":
            self.limit = 600
        else:
            try:
                self.limit = int(raw)
            except ValueError:
                self.limit = 600
        self._hits: dict[str, deque[float]] = defaultdict(deque)
        self._lock = threading.Lock()

    def allow(self, subject: str) -> bool:
        if self.limit <= 0:
            return True
        now = time.monotonic()
        cutoff = now - 60.0
        with self._lock:
            hits = self._hits[subject]
            while hits and hits[0] < cutoff:
                hits.popleft()
            if len(hits) >= self.limit:
                return False
            hits.append(now)
            return True
