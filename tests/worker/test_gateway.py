"""Frame reading falls back to the local FreeRouter gateway when NVIDIA NIM cannot read a picture."""

import pytest

from bedrock import gateway
from errors import NotInvocable


class _Host:
    def __init__(self, *results):
        self.results = list(results)
        self.requests: list[dict] = []

    def respond(self, request, should_stop=None):
        self.requests.append(request)
        result = self.results.pop(0)
        if isinstance(result, Exception):
            raise result
        return result


FRAME = {"model": "nvidia/nemotron-3.5-super-vl-120b-a12b", "fallback_models": ["nvidia/nemotron-3-nano-omni-30b-a3b-reasoning"]}
DOWN = NotInvocable(FRAME["model"], "nim-exhausted: HTTP 503")


def test_a_frame_nim_cannot_read_goes_to_the_gateway_and_nim_is_left_alone_for_a_while():
    nim = _Host(DOWN)
    free = _Host({"output_text": "a"}, {"output_text": "b"})
    frames = gateway.FrameFallback(nim, free)

    assert frames.respond(dict(FRAME))["output_text"] == "a"
    assert frames.respond(dict(FRAME))["output_text"] == "b"

    assert len(nim.requests) == 1
    # NIM gets the primary picture model only: the second NIM picture model times out after five minutes.
    assert nim.requests[0]["fallback_models"] == []
    assert [(row["model"], row["fallback_models"]) for row in free.requests] == [("fr-vision", []), ("fr-vision", [])]
    assert frames.served == 2


def test_a_frame_nim_reads_never_reaches_the_gateway():
    free = _Host()
    frames = gateway.FrameFallback(_Host({"output_text": "nim"}), free)

    assert frames.respond(dict(FRAME))["output_text"] == "nim"
    assert free.requests == []
    assert frames.served == 0


def test_a_busy_gateway_is_waited_out_before_the_meeting_is_told_no_picture_model_answered(monkeypatch):
    waits: list[float] = []
    monkeypatch.setattr(gateway, "_pause", lambda seconds, _should_stop: waits.append(seconds))
    busy = NotInvocable("fr-vision", "freerouter-exhausted: HTTP 503")
    free = _Host(busy, busy, {"output_text": "third"})
    assert gateway.FrameFallback(_Host(DOWN), free).respond(dict(FRAME))["output_text"] == "third"
    assert waits == list(gateway.BACKOFF_SECONDS[:2])

    # A gateway that never answered means there is no picture model at all.
    never = _Host(*[busy] * (len(gateway.BACKOFF_SECONDS) + 1))
    with pytest.raises(NotInvocable):
        gateway.FrameFallback(_Host(DOWN), never).respond(dict(FRAME))


def test_one_frame_the_gateway_cannot_read_is_skipped_once_it_has_read_others(monkeypatch):
    monkeypatch.setattr(gateway, "_pause", lambda *_args: None)
    busy = NotInvocable("fr-vision", "freerouter-exhausted: HTTP 503")
    attempts = len(gateway.BACKOFF_SECONDS) + 1
    free = _Host({"output_text": "first"}, *[busy] * attempts * gateway.GIVE_UP_AFTER)
    frames = gateway.FrameFallback(_Host(DOWN), free)
    assert frames.respond(dict(FRAME))["output_text"] == "first"

    for _ in range(gateway.GIVE_UP_AFTER):
        with pytest.raises(gateway.FrameUnread):
            frames.respond(dict(FRAME))
    # A gateway that keeps failing is not asked again for the rest of the recording.
    calls = len(free.requests)
    with pytest.raises(gateway.FrameUnread):
        frames.respond(dict(FRAME))
    assert len(free.requests) == calls
    assert isinstance(gateway.FrameUnread("x"), RuntimeError)


def test_the_gateway_is_only_offered_on_a_local_run_with_a_key(monkeypatch):
    monkeypatch.setenv("QUOTIENT_ENVIRONMENT", "local")
    monkeypatch.delenv("FREE_ROUTER_LOCAL_API_KEY", raising=False)
    assert gateway.frame_gateway() is None

    monkeypatch.setenv("FREE_ROUTER_LOCAL_API_KEY", "sk-fr-test")
    host = gateway.frame_gateway()
    assert host is not None
    assert host.base_url == "http://127.0.0.1:3301/v1"

    monkeypatch.setenv("QUOTIENT_ENVIRONMENT", "staging")
    assert gateway.frame_gateway() is None
