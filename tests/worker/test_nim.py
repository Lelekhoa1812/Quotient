"""NVIDIA NIM transport: request shaping, response cleaning, routing across keys and models, and the provider plan."""

import json

import pytest

from bedrock import nim, provider
from bedrock.nim import NimTransport, NimUnavailable, build_body, parse_response, strip_keywords, strip_schema
from bedrock.reason import Reasoner
from errors import AnalysisCancelled, NotInvocable

SCHEMA = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "title": "Claims",
    "type": "object",
    "additionalProperties": False,
    "required": ["claims"],
    "properties": {"claims": {"type": "array", "uniqueItems": True, "items": {"type": "string"}}},
}


def request(**extra):
    base = {
        "model": "nvidia/nemotron-3-ultra-550b-a55b",
        "max_output_tokens": 4096,
        "input": [
            {"role": "system", "content": [{"type": "input_text", "text": "Extract claims."}]},
            {"role": "user", "content": [{"type": "input_text", "text": "{\"spans\": []}"}]},
        ],
        "text": {"format": {"type": "json_schema", "name": "meeting.claim.v1", "schema": SCHEMA}},
        "thinking": False,
        "fallback_models": ["poolside/laguna-xs-2.1"],
    }
    base.update(extra)
    return base


def reply(content, status=200, calls=None, finish="stop"):
    message = {"content": content}
    if calls:
        message["tool_calls"] = calls
    return status, json.dumps({"choices": [{"message": message, "finish_reason": finish}], "usage": {"completion_tokens": 5}}).encode()


class Script:
    """A fake network: answers come from a list, and every request is kept."""

    def __init__(self, *answers):
        self.answers = list(answers)
        self.seen = []

    def __call__(self, http_request):
        body = json.loads(http_request.data)
        self.seen.append({"key": http_request.get_header("Authorization"), "body": body})
        answer = self.answers.pop(0) if self.answers else reply("{}")
        return answer if isinstance(answer, tuple) else (answer, b"{}")


@pytest.fixture(autouse=True)
def fresh_state():
    nim.reset_keys_for_tests()
    yield
    nim.reset_keys_for_tests()


def test_a_property_named_like_a_keyword_is_kept():
    # Bug: the digest schema has a required property called "title"; stripping the "title" keyword everywhere deleted it,
    # NIM never wrote it, and every digest was rejected.
    schema = {"type": "object", "title": "Digest", "required": ["title"], "properties": {"title": {"type": "string", "title": "T"}, "items": {"type": "array", "uniqueItems": True, "items": {"type": "string"}}}}
    clean = strip_keywords(schema)
    assert "title" in clean["properties"] and "title" not in clean and "title" not in clean["properties"]["title"]
    assert clean["required"] == ["title"] and "uniqueItems" not in json.dumps(clean)
    body = build_body(request(text={"format": {"type": "json_schema", "name": "d", "schema": schema}}), "m", response_format="schema")
    assert "title" in body["response_format"]["json_schema"]["schema"]["properties"]


def test_schema_is_stripped_of_keywords_nim_cannot_express():
    clean = strip_keywords(SCHEMA)
    assert "uniqueItems" not in json.dumps(clean) and "$schema" not in clean and "title" not in clean
    assert clean["properties"]["claims"]["items"] == {"type": "string"}


def test_body_turns_thinking_off_and_sends_a_strict_schema():
    body = build_body(request(), "nvidia/nemotron-3-ultra-550b-a55b", response_format="schema")
    assert body["chat_template_kwargs"] == {"enable_thinking": False}
    assert body["response_format"]["type"] == "json_schema" and body["response_format"]["json_schema"]["strict"] is True
    assert body["messages"][0] == {"role": "system", "content": "Extract claims."}
    assert body["max_tokens"] == 4096 and body["stream"] is False


def test_thinking_models_are_left_to_think_when_the_plan_says_so():
    body = build_body(request(thinking=True), "nvidia/nemotron-3-ultra-550b-a55b", response_format="schema")
    assert "chat_template_kwargs" not in body


def test_glm_gets_low_reasoning_effort_when_thinking_is_off():
    body = build_body(request(), "z-ai/glm-5.3-flash", response_format="object")
    assert body["reasoning_effort"] == "low" and body["response_format"] == {"type": "json_object"}


def test_a_frame_request_keeps_the_jpeg_on_nim():
    body = build_body(
        request(
            input=[
                {"role": "system", "content": [{"type": "input_text", "text": "Read the frame."}]},
                {"role": "user", "content": [{"type": "input_image", "image_url": "data:image/jpeg;base64,abc"}]},
            ]
        ),
        "nvidia/nemotron-3.5-super-vl-120b-a12b",
        response_format="schema",
    )
    user = body["messages"][-1]
    assert user["role"] == "user"
    assert user["content"] == [{"type": "image_url", "image_url": {"url": "data:image/jpeg;base64,abc"}}]


def test_tools_use_the_openai_function_shape_and_drop_the_schema_format():
    tools = [{"name": "open_spans", "description": "d", "parameters": {"type": "object", "properties": {}}}]
    body = build_body(request(tools=tools), "m", response_format="schema")
    assert body["tools"][0]["function"]["name"] == "open_spans" and "response_format" not in body


def test_response_is_cleaned_of_thinking_and_fences():
    text = parse_response({"choices": [{"message": {"content": "<think>hmm</think>\n```json\n{\"claims\": []}\n```"}}]})["output_text"]
    assert text == '{"claims": []}'
    assert parse_response({"choices": [{"message": {"content": "reasoning...</think>{\"a\": 1}"}}]})["output_text"] == '{"a": 1}'


def test_tool_calls_are_parsed_with_json_arguments():
    parsed = parse_response({"choices": [{"message": {"content": None, "tool_calls": [{"function": {"name": "open_spans", "arguments": "{\"ids\": [\"a\"]}"}}]}}]})
    assert parsed["tool_calls"] == [{"name": "open_spans", "arguments": {"ids": ["a"]}}]


def test_a_nim_429_then_success_is_retried_instead_of_exhausting(monkeypatch):
    import pytest
    from errors import NotInvocable

    monkeypatch.setattr("bedrock.nim.COOLDOWN_DEFAULT_SECONDS", 0.01)
    net = Script((429, b"{}"), reply('{"claims": []}'))
    try:
        out = NimTransport(keys=["nvapi-a"], opener=net).respond(request(fallback_models=[]))
    except NotInvocable as exc:
        pytest.fail(f"429 exhausted instead of retrying: {exc}")
    assert out["output_text"] == '{"claims": []}'
    assert len(net.seen) == 2
    assert net.seen[0]["body"]["model"] == net.seen[1]["body"]["model"]


def test_a_rate_limited_key_is_skipped_and_the_next_key_answers():
    net = Script((429, b"{}"), reply('{"claims": []}'))
    transport = NimTransport(keys=["nvapi-a", "nvapi-b"], opener=net)
    assert transport.respond(request())["output_text"] == '{"claims": []}'
    assert len(net.seen) == 2 and net.seen[0]["key"] != net.seen[1]["key"]


def test_server_named_unimplemented_keywords_are_removed_and_resent_on_the_same_model():
    error = (400, b'{"message":"Grammar error: Unimplemented keys: [\\"minItems\\"]"}')
    net = Script(error, reply('{"claims": []}'))
    out = NimTransport(keys=["nvapi-a"], opener=net).respond(request())
    assert out["output_text"] == '{"claims": []}'
    assert net.seen[0]["body"]["model"] == net.seen[1]["body"]["model"]


def test_a_grammar_the_model_refuses_falls_back_to_json_object_mode():
    net = Script((400, b'{"message":"Bad Request"}'), reply('{"claims": []}'))
    NimTransport(keys=["nvapi-a"], opener=net).respond(request())
    assert net.seen[0]["body"]["response_format"]["type"] == "json_schema"
    assert net.seen[1]["body"]["response_format"] == {"type": "json_object"}


def test_an_empty_reply_moves_to_the_next_model_in_the_plan():
    net = Script(reply(None, finish="length"), reply('{"claims": []}'))
    out = NimTransport(keys=["nvapi-a", "nvapi-b"], opener=net).respond(request())
    assert out["output_text"] == '{"claims": []}'
    assert [item["body"]["model"] for item in net.seen] == ["nvidia/nemotron-3-ultra-550b-a55b", "poolside/laguna-xs-2.1"]


def test_an_invalid_key_is_not_tried_again_in_this_process():
    seen = []

    def net(http_request):
        key = http_request.get_header("Authorization")
        seen.append(key)
        return (401, b"{}") if key == "Bearer nvapi-bad" else reply('{"claims": []}')

    transport = NimTransport(keys=["nvapi-bad", "nvapi-good"], opener=net)
    for _ in range(4):
        assert transport.respond(request())["output_text"] == '{"claims": []}'
    assert seen.count("Bearer nvapi-bad") <= 1  # tried at most once, and only when the shuffle picked it first


def test_when_nothing_answers_the_error_names_exhaustion_and_never_the_key():
    net = Script(*[(500, b"{}")] * 12)
    with pytest.raises(NotInvocable) as raised:
        NimTransport(keys=["nvapi-secret-1"], opener=net).respond(request())
    assert "nim-exhausted" in raised.value.code and "nvapi-secret-1" not in str(raised.value)


def test_a_cancelled_nim_call_closes_the_http_call_already_in_flight(monkeypatch):
    import socket
    import threading
    import time

    from bedrock import nim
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
    monkeypatch.setattr(nim, "BASE_URL", f"http://127.0.0.1:{port}")
    began = time.monotonic()
    with pytest.raises(AnalysisCancelled):
        NimTransport(keys=["nvapi-test"]).respond(request(), should_stop=lambda: time.monotonic() - began > 0.2)
    assert time.monotonic() - began < 1.0
    assert disconnected.wait(1)
    holder.join(2)
    server.close()


def test_a_cancelled_nim_call_does_not_wait_out_the_rate_window():
    import time
    from collections import deque

    from errors import AnalysisCancelled

    nim.reset_keys_for_tests()
    nim._STATE.sent["nvapi-test"] = deque([time.monotonic()] * nim.PER_KEY_PER_MINUTE)
    began = time.monotonic()
    with pytest.raises(AnalysisCancelled):
        NimTransport(keys=["nvapi-test"], opener=lambda _request: (200, b'{"choices":[{"message":{"content":"{\\"claims\\":[]}"}}]}')).respond(
            request(), should_stop=lambda: time.monotonic() - began > 0.2
        )
    assert time.monotonic() - began < 1.0
    nim.reset_keys_for_tests()


def test_a_nim_reply_still_honours_cancel():
    from errors import AnalysisCancelled

    stop = {"on": False}

    def opener(_request):
        stop["on"] = True
        return 200, b'{"choices":[{"message":{"content":"{\\"claims\\":[]}"},"finish_reason":"stop"}]}'

    with pytest.raises(AnalysisCancelled):
        NimTransport(keys=["nvapi-a"], opener=opener).respond(request(), should_stop=lambda: stop["on"])


def test_no_keys_is_a_clear_error():
    with pytest.raises(NimUnavailable):
        NimTransport(keys=[]).respond(request())


def test_keys_load_from_numbered_environment_names(monkeypatch):
    for index in range(1, 10):
        monkeypatch.delenv(f"NVIDIA_NIM_API_KEY_{index}", raising=False)
    monkeypatch.delenv("NVIDIA_NIM_API_KEYS", raising=False)
    monkeypatch.delenv("NIM_SECRET_ARN", raising=False)
    monkeypatch.setenv("NVIDIA_NIM_API_KEY_1", "nvapi-one")
    monkeypatch.setenv("NVIDIA_NIM_API_KEY_3", "nvapi-three")
    monkeypatch.setenv("NVIDIA_NIM_API_KEYS", "nvapi-x, nvapi-y")
    assert nim.load_keys(refresh=True) == ["nvapi-x", "nvapi-y", "nvapi-one", "nvapi-three"]


# --- provider plan -----------------------------------------------------------------------------------------------


def test_bedrock_plan_is_the_pinned_release():
    plans = provider.plans("bedrock")
    assert plans["llm"].model.endswith("claude-haiku-5-5") and plans["slm"].region == "ap-southeast-2"


def test_nim_plan_gives_fast_passes_no_thinking_and_long_reasoning_thinking():
    plans = provider.plans("nim")
    assert plans["slm"].thinking is False and plans["llm"].thinking is True
    assert plans["slm"].region == "nvidia" and plans["llm"].fallbacks


def test_overrides_only_accept_known_roles_and_proven_models():
    assert provider.clean_overrides({"slm": "poolside/laguna-xs-2.1", "llm": "evil/model", "x": "poolside/laguna-xs-2.1"}) == {"slm": "poolside/laguna-xs-2.1"}
    plans = provider.plans("nim", {"slm": "poolside/laguna-xs-2.1"})
    assert plans["slm"].model == "poolside/laguna-xs-2.1" and "poolside/laguna-xs-2.1" not in plans["slm"].fallbacks
    assert plans["slm"].fallbacks[0] == "nvidia/nemotron-3.5-super-vl-120b-a12b"


def test_provider_names_are_normalised():
    assert provider.normalise_provider(" NIM ") == "nim" and provider.normalise_provider("openai") == ""


def test_reasoner_sends_nim_requests_with_the_plan(monkeypatch):
    from registry.load import Registry as registry

    seen = []

    class Fake:
        def respond(self, req):
            seen.append(req)
            return {"output_text": json.dumps({"claims": [], "gaps": []}), "tool_calls": [], "usage": {}}

    reasoner = Reasoner(registry(), Fake(), plans=provider.plans("nim"))
    reasoner.complete(prompt_id="meeting.claim.v1", role="slm", payload={"span_window": [], "proper_nouns": []})
    assert seen and seen[0]["model"] == "nvidia/nemotron-3.5-super-vl-120b-a12b"
    assert seen[0]["thinking"] is False and seen[0]["fallback_models"]
    assert seen[0]["max_output_tokens"] == provider.plans("nim")["slm"].max_output_tokens


def test_reasoner_without_plans_keeps_the_bedrock_request_unchanged():
    from registry.load import Registry as registry

    seen = []

    class Fake:
        def respond(self, req):
            seen.append(req)
            return {"output_text": json.dumps({"claims": [], "gaps": []}), "tool_calls": [], "usage": {}}

    Reasoner(registry(), Fake()).complete(prompt_id="meeting.claim.v1", role="slm", payload={"span_window": [], "proper_nouns": []})
    assert "thinking" not in seen[0] and seen[0]["region"] == "ap-southeast-2"


def test_long_reasoning_calls_to_bedrock_wait_longer_than_fast_ones(monkeypatch):
    from bedrock.wire import _converse_timeout

    monkeypatch.delenv("QUOTIENT_LLM_TIMEOUT_S", raising=False)
    assert _converse_timeout({"effort": "medium"}) == 180
    assert _converse_timeout({"effort": "xhigh"}) == 300
    monkeypatch.setenv("QUOTIENT_LLM_TIMEOUT_S", "9999")
    assert _converse_timeout({"effort": "xhigh"}) == 600
    monkeypatch.setenv("QUOTIENT_LLM_TIMEOUT_S", "x")
    assert _converse_timeout({"effort": "xhigh"}) == 300


class Busy:
    """A transport that fails a set number of times before it answers."""

    def __init__(self, failures, *, passing=True):
        self.failures, self.passing, self.calls = failures, passing, 0

    def respond(self, request, should_stop=None):
        self.calls += 1
        if self.calls <= self.failures:
            raise NotInvocable("m", "nim-exhausted: m: HTTP 429", passing=self.passing)
        return {"output_text": "{}"}


def test_a_busy_host_is_asked_again_after_a_pause():
    transport = Busy(2)
    assert Reasoner(None, transport, patience=(0, 0))._respond({}) == {"output_text": "{}"}
    assert transport.calls == 3


@pytest.mark.parametrize("transport,patience,calls", [(Busy(9), (0, 0), 3), (Busy(1, passing=False), (0, 0), 1), (Busy(1), (), 1)])
def test_patience_ends_and_is_only_for_a_passing_failure(transport, patience, calls):
    with pytest.raises(NotInvocable):
        Reasoner(None, transport, patience=patience)._respond({})
    assert transport.calls == calls


def test_a_second_check_waits_only_once_for_a_busy_host():
    patient, checking = Busy(9), Busy(9)
    with pytest.raises(NotInvocable):
        Reasoner(None, patient, patience=(0, 0, 0))._respond({}, "meeting.digest.v1")
    with pytest.raises(NotInvocable):
        Reasoner(None, checking, patience=(0, 0, 0))._respond({}, "meeting.digest_review.v1")
    assert (patient.calls, checking.calls) == (4, 2)


def test_a_cancel_during_the_pause_stops_the_wait():
    transport = Busy(9)
    reasoner = Reasoner(None, transport, patience=(600,))
    reasoner.should_stop = lambda: transport.calls > 0
    with pytest.raises(AnalysisCancelled):
        reasoner._respond({})
    assert transport.calls == 1


@pytest.mark.parametrize("status,passing", [(503, True), (404, False), (401, False)])
def test_the_router_says_whether_a_failure_will_pass(status, passing):
    script = Script(*[(status, b"{}")] * 20)
    with pytest.raises(NotInvocable) as raised:
        NimTransport(keys=["nvapi-a"], opener=script).respond(request())
    assert raised.value.passing is passing


@pytest.mark.parametrize("status,passing", [(429, True), (500, True), (402, False), (403, False)])
def test_a_status_that_cools_a_key_says_whether_it_will_pass(status, passing):
    # Read from the classifier: routing these would sit through the key's real cooldown.
    assert NimTransport._classify(status, b"{}").is_passing() is passing
