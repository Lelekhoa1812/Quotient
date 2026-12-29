"""A transcript meeting through the Port: submit checks, no audio steps, names from the file, no playback."""

import json
from pathlib import Path

import pytest

from bedrock import nim
from quotient.port import Port, PortError

MARKDOWN = """# Pilot review

**Maya Chen** *[00:00]*: We agreed to ship the pilot in March.
**Jon Park** *[00:20]*: I will own the budget paper by Friday.
**Maya Chen** *[01:05]*: Good. Budget risk is the open issue.
"""


@pytest.fixture(autouse=True)
def clean_nim(monkeypatch):
    for index in range(1, 10):
        monkeypatch.delenv(f"NVIDIA_NIM_API_KEY_{index}", raising=False)
    monkeypatch.delenv("NVIDIA_NIM_API_KEYS", raising=False)
    monkeypatch.delenv("NIM_SECRET_ARN", raising=False)
    monkeypatch.delenv("QUOTIENT_MODEL_PROVIDER", raising=False)
    monkeypatch.delenv("QUOTIENT_SPEECH_PROVIDER", raising=False)
    monkeypatch.setenv("NVIDIA_NIM_API_KEY_1", "nvapi-test")
    monkeypatch.setenv("FISH_AUDIO_API_KEY_1", "fish-test")
    nim.reset_keys_for_tests()
    yield
    nim.reset_keys_for_tests()


def make_port(tmp_path):
    return Port(None, None, None, None, state_path=tmp_path / "state.json")


def submit(port, **extra):
    port._enqueue_analysis = lambda meeting_id: None  # do not start the model pipeline
    return port.submit(subject="me", object_key="uploads/t1/sync.md", context_names=(), idempotency_key=None, **extra)


def test_default_provider_is_nim_and_is_recorded(tmp_path, monkeypatch):
    monkeypatch.setenv("NVIDIA_NIM_API_KEY_1", "nvapi-test")
    monkeypatch.setenv("FISH_AUDIO_API_KEY_1", "fish-test")
    nim.reset_keys_for_tests()
    port = make_port(tmp_path)
    row = port._rows[submit(port)]
    assert row["model_provider"] == "nim" and row["model_overrides"] == {}
    assert row["speech_provider"] == "fish"


def test_bedrock_and_sonic_are_refused(tmp_path, monkeypatch):
    monkeypatch.setenv("NVIDIA_NIM_API_KEY_1", "nvapi-test")
    monkeypatch.setenv("FISH_AUDIO_API_KEY_1", "fish-test")
    nim.reset_keys_for_tests()
    with pytest.raises(PortError, match="not set up"):
        submit(make_port(tmp_path), model_provider="bedrock")
    with pytest.raises(PortError, match="not set up"):
        submit(make_port(tmp_path), speech_provider="sonic")


def test_nim_is_refused_when_the_server_has_no_keys(tmp_path, monkeypatch):
    monkeypatch.delenv("NVIDIA_NIM_API_KEY_1", raising=False)
    nim.reset_keys_for_tests()
    with pytest.raises(PortError, match="not set up"):
        submit(make_port(tmp_path), model_provider="nim")


def test_nim_is_recorded_with_only_proven_overrides(tmp_path, monkeypatch):
    monkeypatch.setenv("NVIDIA_NIM_API_KEY_1", "nvapi-test")
    nim.reset_keys_for_tests()
    port = make_port(tmp_path)
    row = port._rows[submit(port, model_provider="NIM", model_overrides={"slm": "poolside/laguna-xs-2.1", "llm": "not/a-model"})]
    assert row["model_provider"] == "nim" and row["model_overrides"] == {"slm": "poolside/laguna-xs-2.1"}


def test_unknown_provider_is_rejected(tmp_path):
    with pytest.raises(PortError, match="nim, groq or openrouter"):
        submit(make_port(tmp_path), model_provider="openai")


def test_transcript_ingest_builds_the_ledger_and_records_source_and_names(tmp_path, monkeypatch):
    path = tmp_path / "sync.md"
    path.write_text(MARKDOWN, encoding="utf-8")
    import loop.ingest as ingest

    monkeypatch.setattr(ingest, "open_source", lambda key, **kwargs: (path, None))
    port = make_port(tmp_path)
    meeting_id = submit(port)
    ledger = port._ingest_transcript(meeting_id, "uploads/t1/sync.md")
    row = port._rows[meeting_id]
    assert ledger.kind == "transcript" and len([s for s in ledger.spans if s.kind == "speech"]) == 3
    assert row["source"]["kind"] == "transcript" and row["source"]["timings"] == "exact" and row["source"]["speakers"] == 2
    assert row["speaker_names"] == {"spk_0": "Maya Chen", "spk_1": "Jon Park"}


def test_a_name_a_person_typed_is_not_replaced_by_the_file(tmp_path, monkeypatch):
    path = tmp_path / "sync.md"
    path.write_text(MARKDOWN, encoding="utf-8")
    import loop.ingest as ingest

    monkeypatch.setattr(ingest, "open_source", lambda key, **kwargs: (path, None))
    port = make_port(tmp_path)
    meeting_id = submit(port)
    port._rows[meeting_id]["speaker_names"] = {"spk_0": "Maya C."}
    port._ingest_transcript(meeting_id, "uploads/t1/sync.md")
    assert port._rows[meeting_id]["speaker_names"]["spk_0"] == "Maya C."


def test_a_cancelled_transcript_ingest_does_not_keep_reading(tmp_path, monkeypatch):
    from errors import AnalysisCancelled

    path = tmp_path / "sync.md"
    path.write_text(MARKDOWN, encoding="utf-8")
    import loop.ingest as ingest

    monkeypatch.setattr(ingest, "open_source", lambda key, **kwargs: (path, None))
    port = make_port(tmp_path)
    meeting_id = submit(port)
    port._rows[meeting_id]["status"] = "cancelled"
    with pytest.raises(AnalysisCancelled):
        port._ingest_transcript(meeting_id, "uploads/t1/sync.md")


def test_a_transcript_meeting_has_no_playback_url(tmp_path):
    port = make_port(tmp_path)
    meeting_id = submit(port)
    row = port._rows[meeting_id]
    row["status"] = "ready"
    row["source"] = {"kind": "transcript", "timings": "exact"}
    assert port.media_url(meeting_id, "me") is None


def test_unreadable_transcript_gets_a_plain_failure_message(tmp_path):
    from quotient.port import _public_failure
    from transcript.parse import TranscriptError

    assert _public_failure(TranscriptError("This PDF is password-protected.")) == "This PDF is password-protected."


def test_model_options_lists_both_providers_and_the_proven_models(tmp_path, monkeypatch):
    monkeypatch.setenv("NVIDIA_NIM_API_KEY_1", "nvapi-test")
    nim.reset_keys_for_tests()
    options = make_port(tmp_path).model_options()
    assert [p["id"] for p in options["providers"]] == ["bedrock", "nim", "groq", "openrouter"]
    assert options["providers"][0]["available"] is False
    assert options["providers"][1]["available"] is True and options["default"] == "nim"
    assert options["default_speech"] == "fish"
    assert next(item["available"] for item in options["speech"] if item["id"] == "sonic") is False
    ids = {m["id"] for m in options["nim_models"]}
    assert "nvidia/nemotron-3.5-super-vl-120b-a12b" in ids and "nvidia/nemotron-3-ultra-550b-a55b" not in ids
    assert not any("deepseek" in i for i in ids)
    # Bugs vs Fixes
    # Bug: Settings still named GLM key 7 as HTTP 200 without a validated schema after two later probes validated schema on key 7.
    # Fix: Require the GLM catalogue note to name key 7 schema ok, and keep HTTP 429 on keys 1-6.
    glm = next(item for item in options["nim_models"] if item["id"] == "z-ai/glm-5.3-flash")
    assert "Reliable fallback" not in glm["notes"]
    assert "HTTP 429 on keys 1-7" not in glm["notes"]
    assert "HTTP 429 on keys 1-6" in glm["notes"]
    assert "key 7 HTTP 200 without a validated schema" not in glm["notes"]
    assert "key 7 schema ok" in glm["notes"]
    # Bugs vs Fixes
    # Bug: Settings still called OpenRouter Super VL a vision route after the latest vision probe returned HTTP 503 on every OpenRouter key.
    # Fix: Require the OpenRouter Super VL catalogue note to name that 503 result.
    super_vl = next(item for item in options["family_models"] if item["id"] == "nvidia/nemotron-3.5-super-vl:free")
    assert "Free OpenRouter route with vision." not in super_vl["notes"]
    assert "HTTP 503 on keys 1-7" in super_vl["notes"]
    # Bugs vs Fixes
    # Bug: The NIM Super VL catalogue note can omit the latest vision probe after that probe returns 429 and 503.
    # Fix: Require the note to name the latest mixed vision result.
    nim_super = next(item for item in options["nim_models"] if item["id"] == "nvidia/nemotron-3.5-super-vl-120b-a12b")
    assert "Latest vision probe HTTP 429 on keys 5 and 6 and 503 on keys 1, 2, 3, 4, and 7" not in nim_super["notes"]
    assert "Latest vision probe HTTP 429 on key 3 and 503 on keys 1, 2, 4, 5, 6, and 7" not in nim_super["notes"]
    assert "Latest vision probe HTTP 503 on keys 1-7" in nim_super["notes"]
    # Bugs vs Fixes
    # Bug: The Nano Omni catalogue note can omit the latest schema and vision probes after schema validates and vision times out.
    # Fix: Require the note to name both latest results.
    nano = next(item for item in options["nim_models"] if item["id"] == "nvidia/nemotron-3-nano-omni-30b-a3b-reasoning")
    assert "two consecutive schema reads validated on keys 1-7" in nano["notes"]
    assert "vision timed out on keys 1-7" in nano["notes"]
    # Bugs vs Fixes
    # Bug: The Groq catalogue notes can omit the latest key restriction and rate-limit probes.
    # Fix: Require both Groq notes to name those latest results.
    groq_20b = next(item for item in options["family_models"] if item["id"] == "openai/gpt-oss-20b")
    groq_120b = next(item for item in options["family_models"] if item["id"] == "openai/gpt-oss-120b")
    # Bugs vs Fixes
    # Bug: The Groq 20b note still called keys 3 and 7 daily rate limited after key 3 returned a validated schema.
    # Fix: Require key 3 schema ok and key 7 daily rate limited.
    assert "keys 1-2 and 4-6 restricted" in groq_20b["notes"]
    assert "keys 3 and 7 daily rate limited" not in groq_20b["notes"]
    assert "key 3 schema ok" in groq_20b["notes"]
    assert "key 7 daily rate limited" in groq_20b["notes"]
    assert "keys 1-2 and 4-6 restricted" in groq_120b["notes"]
    assert "keys 3 and 7 schema ok" in groq_120b["notes"]
    # Bugs vs Fixes
    # Bug: The Particle catalogue note can omit the latest Kollab schema reads after those reads validate twice.
    # Fix: Require the note to name those two consecutive validated reads.
    particle = next(item for item in options["family_models"] if item["id"] == "particle-ai/particle-1:free")
    assert "two consecutive Kollab schema reads validated" in particle["notes"]
    # Bugs vs Fixes
    # Bug: The Inkling catalogue note can keep an older mixed 503 split after a later probe validates schema on every NIM key.
    # Fix: Require the Inkling note to name schema ok on keys 1-7, and keep Laguna schema ok on keys 1-7.
    inkling = next(item for item in options["nim_models"] if item["id"] == "thinkingmachines/inkling-2-mini")
    laguna = next(item for item in options["nim_models"] if item["id"] == "poolside/laguna-xs-2.1")
    assert "schema ok on keys 1-3 and 6-7" not in inkling["notes"]
    assert "HTTP 503 on keys 4 and 5" not in inkling["notes"]
    assert "schema ok on keys 1-7" in inkling["notes"]
    assert "schema ok on keys 1-7" in laguna["notes"]
    assert json.dumps(options)  # plain data


def test_reindex_of_a_transcript_never_borrows_another_meetings_voices(tmp_path):
    port = make_port(tmp_path)
    meeting_id = submit(port)
    row = port._rows[meeting_id]
    row["source"] = {"kind": "transcript"}
    row["spans"] = [{"span_id": "a", "kind": "speech", "start_ms": 0, "end_ms": 5000, "raw_text": "hello there", "text": "hello there"}]
    called = []
    port._find_cached_turns = lambda *a, **k: called.append(1) or [(0, 5000, "spk_0")]
    ledger = port._reconstruct_ledger(meeting_id, row)
    assert not called and ledger.kind == "transcript" and ledger.turns == []


def test_transcripts_do_not_wait_behind_a_recording_on_the_local_queue(tmp_path, monkeypatch):
    import threading

    monkeypatch.delenv("WORK_QUEUE_URL", raising=False)
    monkeypatch.setenv("QUOTIENT_TRANSCRIPT_THREADS", "2")
    port = make_port(tmp_path)
    started = threading.Event()
    port._analyze = lambda meeting_id: started.set()
    port._rows["t"] = {"meeting_id": "t", "subject": "me", "object_key": "uploads/x/notes.vtt", "status": "queued"}
    port._rows["r"] = {"meeting_id": "r", "subject": "me", "object_key": "uploads/x/call.mp4", "status": "queued"}
    port._active_analysis = "r"  # a long recording is being analysed
    port._enqueue_analysis("t")
    assert started.wait(5), "the transcript waited behind the recording"
    assert port._work_queue.empty()
    port._enqueue_analysis("r")
    assert port._work_queue.get_nowait() == "r"


def test_a_queued_transcript_is_marked_as_one_before_it_is_read(tmp_path):
    port = make_port(tmp_path)
    row = port._rows[submit(port)]  # uploads/t1/sync.md
    assert row["source"] == {"kind": "transcript", "format": "md", "timings": "pending"}
    other = make_port(tmp_path)
    other._enqueue_analysis = lambda meeting_id: None
    recording = other._rows[other.submit(subject="me", object_key="uploads/t2/call.mp4", context_names=(), idempotency_key=None)]
    assert "source" not in recording


def test_a_cancelled_transcript_ingest_does_not_write_source_or_names(tmp_path, monkeypatch):
    from errors import AnalysisCancelled
    import transcript.ingest as tx

    path = tmp_path / "sync.md"
    path.write_text(MARKDOWN, encoding="utf-8")
    import loop.ingest as ingest

    monkeypatch.setattr(ingest, "open_source", lambda key, **kwargs: (path, None))
    port = make_port(tmp_path)
    meeting_id = submit(port)
    real = tx.assemble_transcript

    def assemble_then_cancel(*args, **kwargs):
        result = real(*args, **kwargs)
        port._rows[meeting_id]["status"] = "cancelled"
        return result

    monkeypatch.setattr(tx, "assemble_transcript", assemble_then_cancel)
    with pytest.raises(AnalysisCancelled):
        port._ingest_transcript(meeting_id, "uploads/t1/sync.md")
    row = port._rows[meeting_id]
    assert row.get("source") == {"kind": "transcript", "format": "md", "timings": "pending"}
    assert not row.get("speaker_names")
