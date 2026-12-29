import json

import pytest

from bedrock.limits import PEGASUS_MODEL, PEGASUS_PART_MAX_MS, PEGASUS_REGION, pegasus_output_tokens
from support import registry
from errors import TimestampOutside
from pegasus.client import PegasusClient, build_body, classify_observations
from pegasus.parts import pack_scenes


class Transport:
    def __init__(self, responses):
        self.responses = list(responses)
        self.bodies = []

    def invoke(self, *, model_id, region, body):
        assert model_id == PEGASUS_MODEL
        assert region == PEGASUS_REGION
        assert body["maxOutputTokens"] == pegasus_output_tokens(5_000)
        assert body["temperature"] == 0
        assert body["responseFormat"]["type"] == "json_schema"
        assert body["responseFormat"]["jsonSchema"]["$id"].endswith("meeting.pegasus.v1.json")
        assert "base64String" not in json.dumps(body)
        self.bodies.append(body)
        return self.responses.pop(0)


def test_scene_parts_stay_inside_the_output_window():
    minute = 60_000
    short = pack_scenes([(0, 10 * minute)])
    assert len(short) == 1 and short[0].duration_ms == 10 * minute
    split = pack_scenes([(0, 40 * minute), (40 * minute, 80 * minute)])
    assert [part.duration_ms for part in split] == [40 * minute, 40 * minute]
    long = pack_scenes([(0, 80 * minute)])
    assert [part.duration_ms for part in long] == [PEGASUS_PART_MAX_MS, 80 * minute - PEGASUS_PART_MAX_MS]
    assert all(part.duration_ms <= PEGASUS_PART_MAX_MS for part in long)


def test_length_continuation_discards_the_partial_object():
    partial = '{"observations": ['
    complete = json.dumps(
        {
            "observations": [
                {"statement": "the slide changes", "start_ms": 0, "end_ms": 1000},
                {"statement": "a light flickered"},
            ],
            "notes": ["uncited flicker"],
        }
    )
    transport = Transport(
        [
            {"finishReason": "length", "message": partial},
            {"finishReason": "stop", "message": complete},
        ]
    )
    client = PegasusClient(registry(), transport)
    parts = pack_scenes([(600_000, 605_000)])
    result = client.analyze(parts, lambda part: "s3://axion-meeting-staging-media/part0.mp4", "m")
    assert len(transport.bodies) == 2
    assert all(body["maxOutputTokens"] == pegasus_output_tokens(5_000) for body in transport.bodies)
    assert all(body["temperature"] == 0 for body in transport.bodies)
    assert "additionalProperties" in json.dumps(transport.bodies[0]["responseFormat"])
    assert transport.bodies[0]["inputPrompt"] == registry().prompt("meeting.pegasus.v1").body
    assert transport.bodies[1]["inputPrompt"] == registry().prompt("meeting.pegasus.continue.v1").body
    assert partial not in transport.bodies[1]["inputPrompt"]
    assert transport.bodies[0]["mediaSource"]["s3Location"]["bucketOwner"] == "255834078973"
    assert len(result.observations) == 1
    assert (result.observations[0].start_ms, result.observations[0].end_ms) == (600_000, 601_000)
    assert result.observations[0].can_support_claim is True
    assert len(result.notes) == 2
    assert all(note.can_support_claim is False for note in result.notes)


def test_a_length_continuation_past_the_ceiling_marks_the_scan_incomplete():
    class AlwaysLength:
        def invoke(self, *, model_id, region, body):
            del model_id, region, body
            return {"finishReason": "length", "message": '{"observations": ['}

    client = PegasusClient(registry(), AlwaysLength(), continuation_ceiling=1)
    parts = pack_scenes([(0, 5000)])
    result = client.analyze(parts, lambda part: "s3://axion-meeting-staging-media/part0.mp4", "m")
    assert result.incomplete is True
    assert result.observations == []


def test_cancelling_stops_remaining_pegasus_windows(monkeypatch):
    from errors import AnalysisCancelled
    from pegasus.parts import Part

    monkeypatch.setenv("QUOTIENT_WORKERS", "1")
    calls = {"n": 0}

    class CountingTransport:
        def invoke(self, *, model_id, region, body):
            del model_id, region, body
            calls["n"] += 1
            return {"finishReason": "stop", "message": json.dumps({"observations": [], "notes": []})}

    client = PegasusClient(registry(), CountingTransport())
    parts = [Part(0, 0, 5000), Part(1, 5000, 10000)]
    with pytest.raises(AnalysisCancelled):
        client.analyze(
            parts,
            lambda part: "s3://axion-meeting-staging-media/part.mp4",
            "m",
            should_stop=lambda: calls["n"] >= 1,
        )
    assert calls["n"] == 1


def test_a_pegasus_window_still_honours_cancel(monkeypatch):
    from errors import AnalysisCancelled
    from pegasus.parts import Part

    monkeypatch.setenv("QUOTIENT_WORKERS", "1")
    calls = {"n": 0}

    class CountingTransport:
        def invoke(self, *, model_id, region, body):
            del model_id, region, body
            calls["n"] += 1
            return {
                "finishReason": "stop",
                "message": json.dumps(
                    {"observations": [{"statement": "A slide is shown.", "start_ms": 0, "end_ms": 1000}], "notes": []}
                ),
            }

    client = PegasusClient(registry(), CountingTransport())
    with pytest.raises(AnalysisCancelled):
        client.analyze(
            [Part(0, 0, 5000)],
            lambda part: "s3://axion-meeting-staging-media/part.mp4",
            "m",
            should_stop=lambda: calls["n"] >= 1,
        )
    assert calls["n"] == 1


def test_cancelling_does_not_wait_for_the_pegasus_call_already_in_flight(monkeypatch):
    import time

    from errors import AnalysisCancelled
    from pegasus.parts import Part

    monkeypatch.setenv("QUOTIENT_WORKERS", "1")
    started = {"at": 0.0}

    class SlowTransport:
        def invoke(self, *, model_id, region, body):
            del model_id, region, body
            started["at"] = time.monotonic()
            time.sleep(2)
            return {"finishReason": "stop", "message": json.dumps({"observations": [], "notes": []})}

    client = PegasusClient(registry(), SlowTransport())
    began = time.monotonic()
    with pytest.raises(AnalysisCancelled):
        client.analyze(
            [Part(0, 0, 5000)],
            lambda part: "s3://axion-meeting-staging-media/part.mp4",
            "m",
            should_stop=lambda: started["at"] > 0 and time.monotonic() - started["at"] > 0.2,
        )
    assert time.monotonic() - began < 1.0


def test_output_budget_stays_inside_the_vendor_card_and_times_must_sit_inside_the_part():
    minute = 60_000
    assert pegasus_output_tokens(5_000) == 512
    assert pegasus_output_tokens(3 * minute) == 4096
    assert pegasus_output_tokens(72 * minute) == 98304
    assert pegasus_output_tokens(10 * 60 * minute) == 98304
    schema = {"$id": "https://contracts.quotient.axion/schemas/meeting.pegasus.v1.json", "additionalProperties": False}
    body = build_body("prompt", schema, "s3://bucket/video.mp4", duration_ms=3 * minute)
    assert body["maxOutputTokens"] == 4096
    assert body["responseFormat"]["type"] == "json_schema"
    assert body["responseFormat"]["jsonSchema"] is schema
    part = pack_scenes([(0, 1000)])[0]
    with pytest.raises(TimestampOutside):
        classify_observations(
            {"observations": [{"statement": "late", "start_ms": 0, "end_ms": 5000}]},
            part,
            "m",
        )


def test_missing_pegasus_access_is_not_stored_as_a_failed_window():
    from errors import NotInvocable
    from pegasus.parts import Part

    class Denied:
        def invoke(self, *, model_id, region, body):
            del model_id, region, body
            raise NotInvocable(PEGASUS_MODEL, "AccessDeniedException")

    client = PegasusClient(registry(), Denied())
    with pytest.raises(NotInvocable):
        client.analyze(
            [Part(0, 0, 5000)],
            lambda part: "s3://axion-meeting-staging-media/part.mp4",
            "m",
        )
