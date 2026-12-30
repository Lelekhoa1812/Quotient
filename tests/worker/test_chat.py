"""Groq and OpenRouter chat transports, plans, and transcription span shaping."""

import json

from bedrock import groq, openrouter, provider
from bedrock.chat import ChatTransport, build_chat_body
from sonic.fish import FishClient
from sonic.speech import chunk_pcm, pcm_to_wav, spans_from_payload


SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["claims"],
    "properties": {"claims": {"type": "array", "uniqueItems": True, "items": {"type": "string"}}},
}


def request(**extra):
    base = {
        "model": "openai/gpt-oss-20b",
        "max_output_tokens": 1024,
        "input": [{"role": "user", "content": [{"type": "input_text", "text": "Extract claims."}]}],
        "text": {"format": {"type": "json_schema", "name": "meeting.claim.v1", "schema": SCHEMA}},
        "thinking": False,
        "fallback_models": ["openai/gpt-oss-120b"],
    }
    base.update(extra)
    return base


def test_groq_and_openrouter_plans_use_the_probed_models():
    groq_plans = provider.plans("groq")
    router_plans = provider.plans("openrouter")
    assert groq_plans["slm"].model == "openai/gpt-oss-20b"
    assert groq_plans["llm"].model == "openai/gpt-oss-120b"
    assert router_plans["slm"].model == "nvidia/nemotron-3.5-super-vl:free"
    # Bugs vs Fixes
    # Bug: The OpenRouter header comment called Particle-1 the long-reasoning fallback, while the LLM plan uses Particle first.
    # Fix: Require the LLM plan to use Particle, and require the header comment to name that plan.
    assert router_plans["llm"].model == "particle-ai/particle-1:free"
    assert router_plans["llm"].fallbacks == ("nvidia/nemotron-3.5-super-vl:free",)
    from pathlib import Path
    header = (Path(__file__).resolve().parents[2] / "apps" / "worker" / "bedrock" / "provider.py").read_text().split("from __future__", 1)[0]
    assert "Particle-1 as the long-reasoning fallback" not in header
    assert "Particle-1 for long reasoning" in header
    assert "Super VL as the long-reasoning fallback" in header
    # Bugs vs Fixes
    # Bug: The OpenRouter transport header still said Super VL passed the schema probe and can read images after the latest vision probe returned HTTP 503 on every key.
    # Fix: Require the transport header to name that 503 result and the Particle frame fallback.
    router_header = (Path(__file__).resolve().parents[2] / "apps" / "worker" / "bedrock" / "openrouter.py").read_text().split("from __future__", 1)[0]
    assert "passed the schema probe and can read images" not in router_header
    assert "HTTP 503 on keys 1-7" in router_header
    assert "Particle" in router_header
    assert provider.clean_overrides({"slm": "openai/gpt-oss-120b"}, "groq") == {"slm": "openai/gpt-oss-120b"}
    assert provider.clean_overrides({"slm": "openai/gpt-oss-120b"}, "nim") == {}


def test_chat_body_keeps_schema_and_turns_an_image_into_an_image_url():
    body = build_chat_body(request(), "openai/gpt-oss-20b", response_format="schema", thinking_style="groq")
    assert body["response_format"]["json_schema"]["strict"] is True
    assert "uniqueItems" not in json.dumps(body["response_format"])
    assert body["reasoning_effort"] == "low"
    vision = build_chat_body(
        {
            "model": "nvidia/nemotron-3.5-super-vl:free",
            "max_output_tokens": 512,
            "input": [{"role": "user", "content": [{"type": "input_image", "image_url": "data:image/jpeg;base64,abc"}]}],
        },
        "nvidia/nemotron-3.5-super-vl:free",
        response_format="none",
        thinking_style="openrouter",
    )
    assert vision["messages"][0]["content"][0]["type"] == "image_url"


def test_openrouter_body_turns_reasoning_off_when_thinking_is_false():
    # Bugs vs Fixes
    # Bug: OpenRouter Super VL kept reasoning on, so a short budget spent the tokens on reasoning and left content empty.
    # Fix: When the plan turns thinking off, send reasoning.enabled false.
    off = build_chat_body(request(thinking=False), "nvidia/nemotron-3.5-super-vl:free", response_format="schema", thinking_style="openrouter")
    assert off["reasoning"] == {"enabled": False}
    on = build_chat_body(request(thinking=True), "particle-ai/particle-1:free", response_format="schema", thinking_style="openrouter")
    assert on["reasoning"] == {"enabled": True}


def test_a_429_then_success_is_retried_instead_of_exhausting(monkeypatch):
    import pytest
    from errors import NotInvocable

    monkeypatch.setattr("bedrock.chat.COOLDOWN_DEFAULT_SECONDS", 0.01)
    calls = {"n": 0}

    def opener(_req):
        calls["n"] += 1
        if calls["n"] == 1:
            return 429, b'{"error":{"message":"rate limited"}}'
        payload = {"choices": [{"message": {"content": '{"claims":["Ship"]}'}, "finish_reason": "stop"}]}
        return 200, json.dumps(payload).encode()

    transport = ChatTransport(name="openrouter", base_url=openrouter.BASE_URL, keys=["k1"], thinking_style="openrouter", opener=opener)
    try:
        result = transport.respond(request(model="particle-ai/particle-1:free", fallback_models=[]))
    except NotInvocable as exc:
        pytest.fail(f"429 exhausted instead of retrying: {exc}")
    assert json.loads(result["output_text"])["claims"] == ["Ship"]
    assert calls["n"] == 2


def test_a_429_burst_longer_than_four_minutes_still_retries(monkeypatch):
    import pytest
    from errors import NotInvocable

    clock = {"now": 1000.0}

    def monotonic():
        return clock["now"]

    def sleep(seconds):
        clock["now"] += seconds

    monkeypatch.setattr("bedrock.chat.time.monotonic", monotonic)
    monkeypatch.setattr("bedrock.chat.time.sleep", sleep)
    calls = {"n": 0}

    def opener(_req):
        calls["n"] += 1
        if clock["now"] < 1300.0:
            return 429, b'{"error":{"message":"rate limited"}}'
        payload = {"choices": [{"message": {"content": '{"claims":["Ship"]}'}, "finish_reason": "stop"}]}
        return 200, json.dumps(payload).encode()

    transport = ChatTransport(name="openrouter", base_url=openrouter.BASE_URL, keys=["k1"], thinking_style="openrouter", opener=opener)
    try:
        result = transport.respond(request(model="particle-ai/particle-1:free", fallback_models=[]))
    except NotInvocable as exc:
        pytest.fail(f"long 429 burst exhausted instead of retrying: {exc}")
    assert json.loads(result["output_text"])["claims"] == ["Ship"]
    assert calls["n"] >= 2
    assert clock["now"] >= 1300.0


def test_a_429_primary_does_not_expire_the_fallback_wait(monkeypatch):
    import pytest
    from errors import NotInvocable

    clock = {"now": 1000.0}

    def monotonic():
        return clock["now"]

    def sleep(seconds):
        clock["now"] += seconds

    monkeypatch.setattr("bedrock.chat.time.monotonic", monotonic)
    monkeypatch.setattr("bedrock.chat.time.sleep", sleep)
    seen = []

    def opener(req):
        model = json.loads(req.data.decode())["model"]
        seen.append(model)
        if model == "particle-ai/particle-1:free":
            return 429, b'{"error":{"message":"rate limited"}}'
        payload = {"choices": [{"message": {"content": '{"claims":["Ship"]}'}, "finish_reason": "stop"}]}
        return 200, json.dumps(payload).encode()

    transport = ChatTransport(name="openrouter", base_url=openrouter.BASE_URL, keys=["k1"], thinking_style="openrouter", opener=opener)
    try:
        result = transport.respond(
            request(model="particle-ai/particle-1:free", fallback_models=["nvidia/nemotron-3.5-super-vl:free"])
        )
    except NotInvocable as exc:
        pytest.fail(f"429 primary expired the fallback wait: {exc}")
    assert json.loads(result["output_text"])["claims"] == ["Ship"]
    assert "nvidia/nemotron-3.5-super-vl:free" in seen


def test_chat_transport_rotates_a_restricted_key_then_answers():
    calls = []

    def opener(req):
        calls.append(req.get_header("Authorization"))
        if len(calls) == 1:
            return 400, b'{"error":{"message":"Organization has been restricted."}}'
        payload = {"choices": [{"message": {"content": '{"claims":["Ship"]}'}, "finish_reason": "stop"}]}
        return 200, json.dumps(payload).encode()

    transport = ChatTransport(name="groq", base_url=groq.BASE_URL, keys=["bad", "good"], thinking_style="groq", opener=opener)
    result = transport.respond(request())
    assert json.loads(result["output_text"])["claims"] == ["Ship"]
    assert len(calls) == 2


def test_speech_payload_groups_words_and_wav_wraps_pcm():
    wav = pcm_to_wav(b"\x00\x00" * 160)
    assert wav[:4] == b"RIFF"
    spans = spans_from_payload(
        {"words": [{"text": "Ship", "start": 0.0, "end": 0.3}, {"text": "it", "start": 0.3, "end": 0.5}]},
        meeting_id="m1",
        offset_ms=1000,
        duration_ms=5000,
        session_id="eleven-0",
    )
    assert len(spans) == 1 and spans[0].raw_text == "Ship it" and spans[0].start_ms == 1000
    fish = spans_from_payload(
        {"segments": [{"text": "Ship", "start": 0.0, "end": 0.3}, {"text": "it", "start": 0.3, "end": 0.5}]},
        meeting_id="m1",
        offset_ms=0,
        duration_ms=5000,
        session_id="fish-0",
    )
    assert len(fish) == 1 and fish[0].raw_text == "Ship it" and fish[0].end_ms == 500


def test_fish_asks_for_word_timestamps():
    seen = {}

    def opener(request):
        seen["body"] = request.data
        payload = {"text": "Ship it", "segments": [{"text": "Ship", "start": 0.0, "end": 0.3}, {"text": "it", "start": 0.3, "end": 0.5}]}
        return 200, json.dumps(payload).encode()

    spans, _ = FishClient(keys=["fish-test"], opener=opener).transcribe(b"\x00\x00" * 160, meeting_id="m1")
    body = seen["body"]
    assert b'name="ignore_timestamps"' in body and b"false" in body
    assert b'name="diarize"' in body
    assert len(spans) == 1 and spans[0].raw_text == "Ship it"


def _hold_http(server, disconnected, in_flight):
    import socket
    import time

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


def test_a_cancelled_fish_call_closes_the_http_call_already_in_flight(monkeypatch):
    import socket
    import threading
    import time

    import pytest
    from errors import AnalysisCancelled
    from sonic import fish

    disconnected = threading.Event()
    in_flight = threading.Event()
    server = socket.socket()
    server.bind(("127.0.0.1", 0))
    server.listen(1)
    port = server.getsockname()[1]
    holder = threading.Thread(target=_hold_http, args=(server, disconnected, in_flight), daemon=True)
    holder.start()
    monkeypatch.setattr(fish, "BASE_URL", f"http://127.0.0.1:{port}")
    began = {"at": 0.0}

    def should_stop():
        if not in_flight.is_set():
            return False
        if began["at"] == 0.0:
            began["at"] = time.monotonic()
        return time.monotonic() - began["at"] > 0.2

    client = FishClient(keys=["fish-test"])
    client.should_stop = should_stop
    with pytest.raises(AnalysisCancelled):
        client.transcribe(b"\x00\x00" * 160, meeting_id="m1")
    assert in_flight.wait(2)
    assert began["at"] > 0
    assert time.monotonic() - began["at"] < 1.0
    assert disconnected.wait(1)
    holder.join(2)
    server.close()


def test_a_cancelled_elevenlabs_call_closes_the_http_call_already_in_flight(monkeypatch):
    import socket
    import threading
    import time

    import pytest
    from errors import AnalysisCancelled
    from sonic import eleven
    from sonic.eleven import ElevenClient

    disconnected = threading.Event()
    in_flight = threading.Event()
    server = socket.socket()
    server.bind(("127.0.0.1", 0))
    server.listen(1)
    port = server.getsockname()[1]
    holder = threading.Thread(target=_hold_http, args=(server, disconnected, in_flight), daemon=True)
    holder.start()
    monkeypatch.setattr(eleven, "BASE_URL", f"http://127.0.0.1:{port}")
    began = {"at": 0.0}

    def should_stop():
        if not in_flight.is_set():
            return False
        if began["at"] == 0.0:
            began["at"] = time.monotonic()
        return time.monotonic() - began["at"] > 0.2

    client = ElevenClient(keys=["eleven-test"])
    client.should_stop = should_stop
    with pytest.raises(AnalysisCancelled):
        client.transcribe(b"\x00\x00" * 160, meeting_id="m1")
    assert in_flight.wait(2)
    assert began["at"] > 0
    assert time.monotonic() - began["at"] < 1.0
    assert disconnected.wait(1)
    holder.join(2)
    server.close()


def test_missing_speech_access_is_not_stored_as_missing_speech():
    import pytest
    from errors import NotInvocable
    from sonic.speech import transcribe_chunks

    def post(_wav):
        raise NotInvocable("scribe", "fish-unavailable")

    with pytest.raises(NotInvocable):
        transcribe_chunks(b"\x00\x00" * 160, meeting_id="m1", post=post, session_prefix="fish")


def test_cancelled_chunk_transcription_is_not_stored_as_missing_speech():
    import pytest
    from errors import AnalysisCancelled
    from sonic.speech import transcribe_chunks

    def post(_wav):
        raise AnalysisCancelled()

    with pytest.raises(AnalysisCancelled):
        transcribe_chunks(b"\x00\x00" * 160, meeting_id="m1", post=post, session_prefix="fish")


def test_a_chunk_transcript_still_honours_cancel():
    import pytest
    from errors import AnalysisCancelled
    from sonic.speech import transcribe_chunks

    stop = {"on": False}

    def post(_wav):
        stop["on"] = True
        return {"text": "hello"}

    with pytest.raises(AnalysisCancelled):
        transcribe_chunks(
            b"\x00\x00" * 160,
            meeting_id="m1",
            post=post,
            session_prefix="fish",
            should_stop=lambda: stop["on"],
        )


def test_groq_and_openrouter_availability_follow_numbered_keys(monkeypatch):
    for index in range(1, 10):
        monkeypatch.delenv(f"GROQ_API_KEY_{index}", raising=False)
        monkeypatch.delenv(f"OPEN_ROUTER_API_KEY_{index}", raising=False)
    monkeypatch.delenv("GROQ_API_KEYS", raising=False)
    monkeypatch.delenv("OPEN_ROUTER_API_KEYS", raising=False)
    assert groq.available() is False and openrouter.available() is False
    monkeypatch.setenv("GROQ_API_KEY_3", "gsk-test")
    monkeypatch.setenv("OPEN_ROUTER_API_KEY_1", "sk-or-test")
    assert groq.load_keys() == ["gsk-test"] and openrouter.available() is True


def test_a_cancelled_chat_call_closes_the_http_call_already_in_flight():
    import socket
    import threading
    import time

    import pytest
    from errors import AnalysisCancelled

    disconnected = threading.Event()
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
    began = time.monotonic()
    transport = ChatTransport(name="groq", base_url=f"http://127.0.0.1:{port}", keys=["gsk-test"])
    with pytest.raises(AnalysisCancelled):
        transport.respond(request(), should_stop=lambda: time.monotonic() - began > 0.2)
    assert time.monotonic() - began < 1.0
    assert disconnected.wait(1)
    holder.join(2)
    server.close()


def test_a_cancelled_chat_call_does_not_wait_out_the_rate_window():
    import time
    from collections import deque

    import pytest
    from bedrock.chat import PER_KEY_PER_MINUTE
    from errors import AnalysisCancelled

    def opener(_request):
        return 200, b'{"choices":[{"message":{"content":"{\\"claims\\":[]}"}}]}'

    transport = ChatTransport(name="Groq", base_url="http://127.0.0.1:9", keys=["k1"], opener=opener)
    transport._state.sent["k1"] = deque([time.monotonic()] * PER_KEY_PER_MINUTE)
    began = time.monotonic()
    with pytest.raises(AnalysisCancelled):
        transport.respond(request(), should_stop=lambda: time.monotonic() - began > 0.2)
    assert time.monotonic() - began < 1.0


def test_a_chat_reply_still_honours_cancel():
    import pytest
    from errors import AnalysisCancelled

    stop = {"on": False}

    def opener(_request):
        stop["on"] = True
        return 200, b'{"choices":[{"message":{"content":"{\\"claims\\":[]}"},"finish_reason":"stop"}]}'

    with pytest.raises(AnalysisCancelled):
        ChatTransport(name="Groq", base_url="http://127.0.0.1:9", keys=["k"], opener=opener).respond(
            request(), should_stop=lambda: stop["on"]
        )


def test_a_sliver_after_the_last_full_chunk_is_not_sent_on_its_own():
    five_minutes = 5 * 60 * 16000 * 2
    chunks = chunk_pcm(b"\0" * (five_minutes * 2 + 342))
    assert [(start, len(body)) for start, body in chunks] == [(0, five_minutes), (five_minutes // 2, five_minutes + 342)]
    # A last chunk of a second or more is still its own, and a very short recording is sent as it is.
    assert len(chunk_pcm(b"\0" * (five_minutes + 32000))) == 2
    assert len(chunk_pcm(b"\0" * 342)) == 1

