# Motivation vs Logic
# Motivation: The queue sort needs one pinned Jev call and must finish when TypeSafe does not answer.
# Logic: POST systemone as jev-1.13.0 with a 10s timeout. Honor retry-after on 429 once. Any other failure raises a status-only error.

from __future__ import annotations

import http.client
import json
import os
import socket
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime

from errors import AnalysisCancelled

MODEL = "jev-1.13.0"
ENDPOINT = "https://api.typesafe.ai/v1/systemone"
TIMEOUT_SECONDS = 10


class JevFailed(RuntimeError):
    def __init__(self, status: int):
        self.status = int(status)
        super().__init__(f"jev request failed ({self.status})")


class Client:
    def __init__(self, key: str, transport=None, sleep=None):
        self._key = key
        self._transport = transport
        self._sleep = sleep if sleep is not None else time.sleep

    def __repr__(self) -> str:
        return "Client()"

    @classmethod
    def from_env(cls, env=None, transport=None, sleep=None):
        source = os.environ if env is None else env
        key = source.get("JEV_TYPESAFE_API_KEY") or source.get("TYPESAFE_API_KEY")
        if not isinstance(key, str) or not key.strip():
            return None
        return cls(key.strip(), transport=transport, sleep=sleep)

    def evaluate(self, payload: dict, should_stop=None) -> dict:
        # Bugs vs Fixes
        # Bug: A cancelled meeting still waits on the Jev HTTP call already in flight, and a closed socket is stored as a Jev miss.
        # Fix: Pass the stop flag into the HTTP open, and let AnalysisCancelled leave this call unchanged.
        if should_stop is not None and should_stop():
            raise AnalysisCancelled()
        status, headers, raw = self._exchange(payload, should_stop)
        if status == 429:
            if should_stop is not None and should_stop():
                raise AnalysisCancelled()
            # Bugs vs Fixes
            # Bug: A 429 retry sleeps the full Retry-After, so cancel is ignored for up to 10 seconds.
            # Fix: Poll the stop flag during that wait and raise AnalysisCancelled immediately.
            wait = min(TIMEOUT_SECONDS, _retry_after(headers))
            if should_stop is None:
                self._sleep(wait)
            else:
                deadline = time.monotonic() + wait
                while True:
                    if should_stop():
                        raise AnalysisCancelled()
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        break
                    self._sleep(min(0.05, remaining))
            if should_stop is not None and should_stop():
                raise AnalysisCancelled()
            status, headers, raw = self._exchange(payload, should_stop)
        if status != 200:
            raise JevFailed(status) from None
        try:
            data = json.loads(raw)
        except (json.JSONDecodeError, UnicodeDecodeError):
            raise JevFailed(status) from None
        if not isinstance(data, dict):
            raise JevFailed(status) from None
        # Bugs vs Fixes
        # Bug: Cancel can land after a Jev response is parsed, and that object is still returned.
        # Fix: Stop before the parsed response leaves evaluate() if the meeting is already cancelled.
        if should_stop is not None and should_stop():
            raise AnalysisCancelled()
        return data

    def _exchange(self, payload: dict, should_stop=None) -> tuple[int, dict, bytes]:
        started = time.perf_counter()
        raw = json.dumps(payload).encode("utf-8")
        try:
            result = self._send(raw, payload, should_stop)
        except AnalysisCancelled:
            raise
        except Exception as exc:
            _audit_api(status=0, ms=_elapsed_ms(started), request_bytes=len(raw), error=type(exc).__name__)
            raise
        _audit_api(status=result[0], ms=_elapsed_ms(started), request_bytes=len(raw), response_bytes=len(result[2]))
        return result

    def _send(self, raw: bytes, payload: dict, should_stop=None) -> tuple[int, dict, bytes]:
        if self._transport is not None:
            if should_stop is not None and should_stop():
                raise AnalysisCancelled()
            status, headers, body = self._transport(payload)
            if isinstance(body, str):
                body = body.encode()
            return int(status), dict(headers or {}), body
        request = urllib.request.Request(
            ENDPOINT,
            data=raw,
            headers={
                "Authorization": f"Bearer {self._key}",
                "Content-Type": "application/json",
                "Accept": "application/json",
            },
            method="POST",
        )
        try:
            if should_stop is None:
                with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as response:
                    return response.status, dict(response.headers), response.read()
            return _open_http(request, TIMEOUT_SECONDS, should_stop)
        except AnalysisCancelled:
            raise
        except urllib.error.HTTPError as exc:
            code = exc.code
            headers = dict(exc.headers or {})
            detail = exc.read()
            return code, headers, detail
        except Exception:
            raise JevFailed(0) from None


def _open_http(request, timeout: int, should_stop) -> tuple[int, dict, bytes]:
    # Bugs vs Fixes
    # Bug: urllib.request.urlopen cannot close the socket until the status line returns, so cancel leaves TypeSafe holding the call.
    # Fix: Connect first, keep the socket, and close it as soon as the meeting is cancelled.
    parsed = urllib.parse.urlsplit(request.full_url)
    connector = http.client.HTTPSConnection if parsed.scheme == "https" else http.client.HTTPConnection
    conn = connector(parsed.hostname, parsed.port, timeout=timeout)
    holder: dict = {"conn": conn}
    conn.connect()
    holder["sock"] = conn.sock

    def run() -> None:
        try:
            path = parsed.path or "/"
            if parsed.query:
                path = f"{path}?{parsed.query}"
            conn.request(request.get_method(), path, body=request.data, headers=dict(request.header_items()))
            holder["sock"] = conn.sock
            response = conn.getresponse()
            holder["status"] = response.status
            holder["headers"] = dict(response.headers)
            holder["body"] = response.read()
        except Exception as exc:
            holder["error"] = exc
        finally:
            try:
                conn.close()
            except Exception:
                pass

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    while thread.is_alive():
        if should_stop():
            sock = holder.get("sock") or getattr(conn, "sock", None)
            if sock is not None:
                try:
                    sock.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass
                try:
                    sock.close()
                except OSError:
                    pass
            try:
                conn.close()
            except Exception:
                pass
            raise AnalysisCancelled()
        thread.join(0.05)
    if should_stop():
        raise AnalysisCancelled()
    if "error" in holder:
        raise holder["error"]
    return int(holder.get("status") or 0), dict(holder.get("headers") or {}), holder.get("body") or b""


# Motivation vs Logic
# Motivation: --logs has to show each Jev call's status and duration.
# Logic: Write one audit line after the exchange. Leave the key and the body out.
def _elapsed_ms(started: float) -> int:
    return int((time.perf_counter() - started) * 1000)


def _audit_api(**fields: object) -> None:
    if not os.environ.get("QUOTIENT_AUDIT_LOG"):
        return
    try:
        from audit import record
    except ImportError:
        return
    record("api", "jev", model=MODEL, host="api.typesafe.ai", **fields)


def _retry_after(headers) -> float:
    if not headers:
        return 0.0
    raw = headers.get("Retry-After")
    if raw is None:
        raw = headers.get("retry-after")
    if raw is None:
        return 0.0
    try:
        return max(0.0, float(raw))
    except (TypeError, ValueError):
        pass
    try:
        when = parsedate_to_datetime(str(raw))
        if when.tzinfo is None:
            when = when.replace(tzinfo=timezone.utc)
        return max(0.0, (when - datetime.now(timezone.utc)).total_seconds())
    except (TypeError, ValueError, OverflowError):
        return 0.0
