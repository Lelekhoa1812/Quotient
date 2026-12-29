import pytest

from bedrock.wire import _SonicSession, _pegasus_response


def test_missing_bedrock_credentials_raise_bedrock_unavailable(monkeypatch):
    import bedrock.wire as wire

    monkeypatch.delenv("AWS_BEARER_TOKEN_BEDROCK", raising=False)
    monkeypatch.delenv("AWS_BEDROCK_API_KEY", raising=False)
    monkeypatch.setattr(wire, "iam_credentials", lambda: None)
    with pytest.raises(wire.BedrockUnavailable, match="not configured"):
        wire.Transport()


def test_sonic_budget_cap_deny_is_not_reported_as_a_sign_in_problem():
    session = object.__new__(_SonicSession)
    session._status = 403
    session._model_id = "amazon.nova-2-5-sonic"
    session._error = (
        "AccessDeniedException: User is not authorized to perform: "
        "bedrock:InvokeModelWithBidirectionalStream with an explicit deny in an "
        "identity-based policy: BedrockBudgetHardCapDeny"
    )

    with pytest.raises(RuntimeError) as error:
        session._raise_status()

    message = str(error.value)
    assert "BedrockBudgetHardCapDeny" in message
    assert "configured AWS identity" not in message


def test_sonic_forbidden_response_has_safe_configuration_guidance():
    session = object.__new__(_SonicSession)
    session._status = 403
    session._model_id = "amazon.nova-2-5-sonic"
    session._error = "sonic HTTP 403"

    with pytest.raises(RuntimeError) as error:
        session._raise_status()

    message = str(error.value)
    assert "configured AWS identity" in message
    assert "Sonic model access" in message
    assert "bidirectional-stream permission" in message


def test_send_all_waits_for_a_busy_non_blocking_socket_instead_of_failing():
    import ssl

    from bedrock import wire

    class Busy:
        """Refuses the first write, then accepts at most 3 bytes at a time."""

        def __init__(self):
            self.refusals = 2
            self.received = bytearray()

        def send(self, view):
            if self.refusals:
                self.refusals -= 1
                raise ssl.SSLWantWriteError("busy")
            chunk = bytes(view[:3])
            self.received.extend(chunk)
            return len(chunk)

        def fileno(self):
            raise OSError  # forces the select() path to be patched out below

    sock = Busy()
    original = wire.select.select
    wire.select.select = lambda r, w, x, t: ([], [], [])
    try:
        wire._send_all(sock, b"abcdefgh")
    finally:
        wire.select.select = original
    assert bytes(sock.received) == b"abcdefgh"


def test_send_all_gives_up_after_its_deadline():
    import pytest
    import ssl

    from bedrock import wire

    class Never:
        def send(self, view):
            raise ssl.SSLWantWriteError("busy")

    original = wire.select.select
    wire.select.select = lambda r, w, x, t: ([], [], [])
    try:
        with pytest.raises(RuntimeError, match="send timed out"):
            wire._send_all(Never(), b"x", timeout=0.05)
    finally:
        wire.select.select = original


def test_send_all_waits_for_readability_when_tls_needs_to_read_first():
    import ssl

    from bedrock import wire

    class NeedsRead:
        def __init__(self):
            self.state = 0
            self.received = bytearray()

        def send(self, view):
            self.state += 1
            if self.state == 1:
                raise ssl.SSLWantReadError("read first")
            self.received.extend(bytes(view))
            return len(view)

    waited = []
    original = wire.select.select
    wire.select.select = lambda r, w, x, t: waited.append(("read" if r else "write")) or ([], [], [])
    try:
        sock = NeedsRead()
        wire._send_all(sock, b"hello")
    finally:
        wire.select.select = original
    assert waited == ["read"] and bytes(sock.received) == b"hello"


def test_pegasus_1_5_stop_reason_becomes_finish_reason():
    # Motivation vs Logic
    # Motivation: Pegasus 1.5 returns stopReason. The client still branches on finishReason.
    # Logic: Copy stopReason into finishReason and leave the JSON message untouched.
    mapped = _pegasus_response(
        {
            "message": '{"observations":[]}',
            "stopReason": "length",
            "input_tokens": 10,
            "output_tokens": 4,
        }
    )
    assert mapped == {"finishReason": "length", "message": '{"observations":[]}'}


def test_respond_posts_to_converse_and_never_the_responses_endpoint():
    # Bugs vs Fixes
    # Bug: A non-Converse model id was posted to /openai/v1/responses.
    # Fix: respond() always targets /converse, including for the Haiku pin.
    from bedrock.wire import Transport

    seen: list[str] = []

    def opener(request):
        seen.append(request.full_url)
        return 200, b'{"output":{"message":{"role":"assistant","content":[{"text":"ok"}]}}}'

    result = Transport(token="local-token", opener=opener).respond(
        {
            "model": "au.anthropic.claude-haiku-5-5",
            "region": "ap-southeast-2",
            "input": [{"role": "user", "content": [{"type": "input_text", "text": "hello"}]}],
        }
    )
    assert result["output_text"] == "ok"
    assert seen == [
        "https://bedrock-runtime.ap-southeast-2.amazonaws.com/model/au.anthropic.claude-haiku-5-5/converse"
    ]
    assert "/openai/v1/responses" not in seen[0]


def test_to_converse_body_and_response_extraction():
    from bedrock.wire import _converse_response, _to_converse_body

    req = {
        "model": "au.anthropic.claude-haiku-5-5",
        "max_output_tokens": 128000,
        "effort": "xhigh",
        "prompt_cache_options": {"mode": "explicit", "ttl": "30m"},
        "input": [
            {
                "role": "system",
                "content": [
                    {
                        "type": "input_text",
                        "text": "System prefix prompt",
                        "prompt_cache_breakpoint": {"mode": "explicit"},
                    }
                ],
            },
            {"role": "user", "content": [{"type": "input_text", "text": "Hello world"}]},
        ],
        "tools": [
            {
                "name": "search_docs",
                "description": "Search internal docs",
                "parameters": {
                    "type": "object",
                    "properties": {"query": {"type": "string"}},
                    "required": ["query"],
                },
            }
        ],
    }

    body = _to_converse_body(req)
    assert body["additionalModelRequestFields"]["thinking"]["type"] == "adaptive"
    assert body["additionalModelRequestFields"]["output_config"]["effort"] == "xhigh"
    assert body["inferenceConfig"]["maxTokens"] == 128000
    assert body["system"][0]["text"] == "System prefix prompt"
    assert body["system"][1] == {"cachePoint": {"type": "default"}}
    assert body["messages"][0]["role"] == "user"
    assert body["messages"][0]["content"][0]["text"] == "Hello world"
    assert body["toolConfig"]["tools"][0]["toolSpec"]["name"] == "search_docs"
    assert body["toolConfig"]["tools"][0]["toolSpec"]["inputSchema"]["json"]["additionalProperties"] is False

    # Test response parsing
    mock_data = {
        "output": {
            "message": {
                "role": "assistant",
                "content": [
                    {"reasoningContent": {"reasoningText": {"text": "thinking..."}}},
                    {"text": "Here is the result"},
                    {"toolUse": {"name": "search_docs", "input": {"query": "pricing"}}},
                ],
            }
        },
        "usage": {
            "cacheReadInputTokens": 1024,
            "inputTokens": 200,
            "outputTokens": 50,
        },
    }
    parsed = _converse_response(mock_data)
    assert parsed["output_text"] == "Here is the result"
    assert parsed["tool_calls"] == [{"name": "search_docs", "arguments": {"query": "pricing"}}]
    assert parsed["usage"]["cached_tokens"] == 1024


def test_a_cancelled_invoke_closes_the_http_call_already_in_flight():
    import socket
    import threading
    import time

    from errors import AnalysisCancelled
    from bedrock.wire import Transport

    disconnected = threading.Event()
    in_flight = threading.Event()
    server = socket.socket()
    server.bind(("127.0.0.1", 0))
    server.listen(1)
    port = server.getsockname()[1]

    def hold():
        conn, _ = server.accept()
        conn.settimeout(0.1)
        idle = time.monotonic() + 0.3
        while time.monotonic() < idle:
            try:
                chunk = conn.recv(65536)
                if chunk == b"":
                    disconnected.set()
                    conn.close()
                    return
                if chunk:
                    in_flight.set()
                idle = time.monotonic() + 0.3
            except socket.timeout:
                continue
        deadline = time.monotonic() + 2
        while time.monotonic() < deadline:
            try:
                if conn.recv(1) == b"":
                    disconnected.set()
                    break
            except socket.timeout:
                continue
        conn.close()

    holder = threading.Thread(target=hold, daemon=True)
    holder.start()
    began = {"at": 0.0}

    def should_stop():
        if not in_flight.is_set():
            return False
        if began["at"] == 0.0:
            began["at"] = time.monotonic()
        return time.monotonic() - began["at"] > 0.2

    with pytest.raises(AnalysisCancelled):
        Transport(token="local-token")._post(
            f"http://127.0.0.1:{port}/invoke",
            {"ok": True},
            model_id="pegasus",
            operation="invoke",
            timeout=5,
            should_stop=should_stop,
        )
    assert in_flight.wait(3)
    assert began["at"] > 0
    assert time.monotonic() - began["at"] < 1.0
    assert disconnected.wait(1)
    holder.join(2)
    server.close()


def test_respond_forwards_cancel_into_the_http_post(monkeypatch):
    from bedrock.wire import Transport

    seen: dict = {}

    def fake_post(self, url, body, **kwargs):
        del self, url, body
        seen.update(kwargs)
        return {"output": {"message": {"role": "assistant", "content": [{"text": "ok"}]}}}

    monkeypatch.setattr(Transport, "_post", fake_post)
    stop = lambda: False
    Transport(token="local-token").respond(
        {
            "model": "au.anthropic.claude-haiku-5-5",
            "region": "ap-southeast-2",
            "input": [{"role": "user", "content": [{"type": "input_text", "text": "hello"}]}],
        },
        should_stop=stop,
    )
    assert seen.get("should_stop") is stop


def test_a_bedrock_reply_still_honours_cancel():
    import pytest
    from errors import AnalysisCancelled
    from bedrock.wire import Transport

    stop = {"on": False}

    def opener(request):
        del request
        stop["on"] = True
        return 200, b'{"output":{"message":{"role":"assistant","content":[{"text":"ok"}]}}}'

    with pytest.raises(AnalysisCancelled):
        Transport(token="local-token", opener=opener).respond(
            {
                "model": "au.anthropic.claude-haiku-5-5",
                "region": "ap-southeast-2",
                "input": [{"role": "user", "content": [{"type": "input_text", "text": "hello"}]}],
            },
            should_stop=lambda: stop["on"],
        )


def test_a_hung_credential_export_does_not_stall_signing(tmp_path, monkeypatch):
    import os
    import threading
    import time

    from bedrock import wire

    fake = tmp_path / "aws"
    fake.write_text("#!/bin/sh\nsleep 60\n")
    fake.chmod(0o755)
    monkeypatch.setenv("PATH", f"{tmp_path}{os.pathsep}{os.environ.get('PATH', '')}")
    monkeypatch.delenv("AWS_CONTAINER_CREDENTIALS_RELATIVE_URI", raising=False)
    monkeypatch.delenv("AWS_CONTAINER_CREDENTIALS_FULL_URI", raising=False)
    wire.invalidate_iam()
    outcome: dict = {}

    def run():
        outcome["value"] = wire.iam_credentials()
        outcome["done"] = True

    worker = threading.Thread(target=run)
    started = time.monotonic()
    worker.start()
    worker.join(5)
    assert outcome.get("done") is True
    assert time.monotonic() - started < 5


def test_a_cancelled_bedrock_retry_does_not_wait_out_the_backoff():
    import time

    from bedrock.wire import Transport
    from errors import AnalysisCancelled

    calls = {"n": 0}
    first = {"t": None}

    def opener(_request):
        calls["n"] += 1
        first["t"] = time.monotonic()
        return 500, b"{}"

    # Bugs vs Fixes
    # Bug: The cancel bound started before Transport construction, so a slow sign-in made a prompt cancel look like a waited backoff.
    # Fix: Measure from the first 500. A cancelled retry must stop then, not after the backoff.
    with pytest.raises(AnalysisCancelled):
        Transport(token="test", opener=opener).respond(
            {"model": "m", "input": [], "max_output_tokens": 16},
            should_stop=lambda: calls["n"] >= 1,
        )
    assert calls["n"] == 1
    assert first["t"] is not None
    assert time.monotonic() - first["t"] < 0.5
