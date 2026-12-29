import threading
from pathlib import Path
from types import SimpleNamespace

import pytest

from identity.resolve import Identity
from quotient.port import Port, PortError


def _port(tmp_path: Path, status="needs_review") -> Port:
    port = Port(None, None, None, None, tmp_path / "state.json")
    port._rows["m1"] = {
        "meeting_id": "m1", "subject": "me", "status": status, "revisions": [], "object_key": "uploads/x/a.mp4",
        "spans": [
            {"span_id": "a", "speaker_hypothesis_id": "spk_0", "speaker_display": None},
            {"span_id": "b", "speaker_hypothesis_id": "spk_1", "speaker_display": None},
            {"span_id": "c", "speaker_hypothesis_id": "spk_3", "speaker_display": None},
        ],
        "digest": None, "context_names": [],
    }
    return port


def _wait(event: threading.Event):
    assert event.wait(5), "the reindex thread never ran"


def test_a_name_change_makes_the_analysis_stale_until_a_reindex_finishes(tmp_path):
    port = _port(tmp_path)
    row = port.revise_speaker("m1", "me", "a", "hypothesis", "Priya")
    assert row["identity_revision"] == 1 and not row.get("analysed_identity_revision")
    port._project_identity(port._rows["m1"], SimpleNamespace(visual_identities=[], screens=[], sightings=[]), None)
    assert port._rows["m1"]["analysed_identity_revision"] == 1
    assert port._rows["m1"]["identities"]["spk_0"]["source"] == "user"


def test_a_merge_rewrites_leftover_voice_ids_in_claims_and_the_digest(tmp_path):
    port = _port(tmp_path)
    row = port._rows["m1"]
    row["claims"] = [{"claim_id": "c1", "text": "Speaker hypothesis spk_0 will try it independently."}]
    row["findings"] = [{"finding_id": "f1", "text": "Spk_0 says they will try it themselves."}]
    row["synthesis"] = [{"sentence_id": "s1", "text": "Spk_0 says they will try it themselves."}]
    row["digest"] = {
        "title": "kept",
        "actions": [{"task": "Try it", "assignee": "spk_0"}],
        "open_questions": [{"question": "Ready?", "asked_by": "spk_0"}],
        "perspectives": [],
        "decisions": [],
    }
    row["gaps"] = [{"span_ids": ["a"], "reason": "The incomplete line does not establish what spk_0 can do."}]
    row["charts"] = [{"id": "speakers", "rows": [{"label": "spk_0", "value": 1}]}]

    class Model:
        def complete(self, **kwargs):
            del kwargs
            return SimpleNamespace(output={"identities": [], "merges": [{"keep_voice_id": "spk_1", "merge_voice_id": "spk_0"}]})

    ledger = SimpleNamespace(
        turns=[(0, 1000, "spk_0"), (1000, 2000, "spk_1")],
        sightings=[],
        screens=[],
        visual_identities=[],
        known_names={},
    )
    port._project_identity(row, ledger, row["digest"], reasoner=Model(), registry=object())
    assert row["spans"][0]["speaker_hypothesis_id"] == "spk_1"
    assert row["claims"][0]["text"] == "Speaker hypothesis spk_1 will try it independently."
    assert row["findings"][0]["text"] == "Spk_1 says they will try it themselves."
    assert row["synthesis"][0]["text"] == "Spk_1 says they will try it themselves."
    assert row["digest"]["actions"][0]["assignee"] == "spk_1"
    assert row["digest"]["open_questions"][0]["asked_by"] == "spk_1"
    assert row["gaps"][0]["reason"] == "The incomplete line does not establish what spk_1 can do."
    assert row["charts"][0]["rows"][0]["label"] == "spk_1"


def test_a_merge_is_remembered_by_voice_id_and_replayed_on_a_new_run(tmp_path):
    port = _port(tmp_path)
    port.merge_speakers("m1", "me", "a", "c", "Priya")  # spk_3 folds into spk_0
    port.merge_speakers("m1", "me", "b", "a", "Priya")  # spk_0 (now spk_1's) folds into spk_1
    merges = port._rows["m1"]["speaker_merges"]
    assert merges == {"spk_3": "spk_0", "spk_0": "spk_1"} or merges == {"spk_3": "spk_1", "spk_0": "spk_1"}
    spans = [SimpleNamespace(speaker_hypothesis_id=voice) for voice in ("spk_0", "spk_1", "spk_3", None)]
    ledger = SimpleNamespace(spans=spans, visual_identities=[Identity("spk_5", "Jason", "visual", 0.9)], known_names={})
    port._apply_identity_state("m1", ledger)
    assert [span.speaker_hypothesis_id for span in spans] == ["spk_1", "spk_1", "spk_1", None]
    assert ledger.known_names["spk_5"] == "Jason" and ledger.known_names["spk_1"] == "Priya"


def test_a_typed_name_outranks_the_picture_in_known_names(tmp_path):
    port = _port(tmp_path)
    port.revise_speaker("m1", "me", "a", "hypothesis", "Typed")
    ledger = SimpleNamespace(spans=[], visual_identities=[Identity("spk_0", "Seen", "visual", 0.9)], known_names={})
    port._apply_identity_state("m1", ledger)
    assert ledger.known_names == {"spk_0": "Typed"}


def test_reindex_runs_again_and_a_failure_keeps_the_earlier_analysis(tmp_path):
    port = _port(tmp_path, "ready")
    done = threading.Event()
    seen = {}

    def boom(meeting_id, object_key, names, reindex=False):
        seen["reindex"] = reindex
        done.set()
        raise RuntimeError("model unavailable")

    port._run_meeting = boom
    row = port.reindex("m1", "me")
    assert row["reindexing"] is True and row["status"] == "queued"
    _wait(done)
    for _ in range(100):
        if not port._rows["m1"].get("reindexing"):
            break
        threading.Event().wait(0.02)
    final = port._rows["m1"]
    assert seen["reindex"] is True
    assert final["status"] == "ready" and final["reindexing"] is False and final["reindex_error"]
    assert "previous_status" not in final


def test_reindex_is_refused_while_running_or_after_a_stop(tmp_path):
    port = _port(tmp_path, "working")
    with pytest.raises(PortError):
        port.reindex("m1", "me")
    port._rows["m1"]["status"] = "cancelled"
    with pytest.raises(PortError):
        port.reindex("m1", "me")
    with pytest.raises(PortError):
        port.reindex("nope", "me")
    with pytest.raises(PortError):
        port.reindex("m1", "someone else")


def test_stopping_a_reindex_keeps_the_analysis_and_ignores_its_late_result(tmp_path):
    port = _port(tmp_path, "needs_review")
    gate = threading.Event()
    release = threading.Event()

    def slow(meeting_id, object_key, names, reindex=False):
        gate.set()
        release.wait(5)

    port._run_meeting = slow
    port.reindex("m1", "me")
    _wait(gate)
    row = port.cancel("m1", "me")
    assert row["status"] == "needs_review" and row["reindexing"] is False
    assert port._is_cancelled("m1") is True  # the running thread is told to stop
    port._fail("m1", "late failure")  # a late failure from the stopped run must not overwrite the analysis
    assert port._rows["m1"]["status"] == "needs_review"
    release.set()
    # A later reindex is a new run and is not treated as stopped.
    port.reindex("m1", "me")
    assert port._is_cancelled("m1") is False


def test_a_cancelled_reindex_does_not_rebuild_the_meeting_from_scratch(tmp_path, monkeypatch):
    from errors import AnalysisCancelled

    port = _port(tmp_path, "working")
    assembled = {"n": 0}

    def boom(*_args, **_kwargs):
        raise AnalysisCancelled()

    def assemble(*_args, **_kwargs):
        assembled["n"] += 1
        raise AssertionError("full assemble ran after cancel")

    port._reconstruct_ledger = boom
    monkeypatch.setattr("loop.ingest.assemble", assemble)
    monkeypatch.setattr("loop.ingest.open_source", lambda *_args, **_kwargs: (_ for _ in ()).throw(AssertionError("fetch ran after cancel")))
    with pytest.raises(AnalysisCancelled):
        port._run_meeting("m1", "uploads/x/a.mp4", (), reindex=True)
    assert assembled["n"] == 0


def test_reindex_does_not_attach_another_recordings_voices_by_duration(tmp_path, monkeypatch):
    import json
    from pathlib import Path

    foreign = tmp_path / "foreign.json"
    foreign.write_text(json.dumps([[0, 8000, "spk_9"]]), encoding="utf-8")
    real_is_dir = Path.is_dir
    real_glob = Path.glob

    def is_dir(self):
        text = str(self)
        if text.endswith("/tmp/quotient/artifacts") or text.endswith("/cache/artifacts"):
            return True
        return real_is_dir(self)

    def glob(self, pattern):
        text = str(self)
        if text.endswith("/tmp/quotient/artifacts") or text.endswith("/cache/artifacts"):
            return iter([foreign])
        return real_glob(self, pattern)

    monkeypatch.setattr(Path, "is_dir", is_dir)
    monkeypatch.setattr(Path, "glob", glob)
    port = Port(None, None, None, None, tmp_path / "state.json")
    row = {
        "meeting_id": "m1",
        "subject": "me",
        "object_key": "uploads/x/a.mp4",
        "source": {"kind": "audio"},
        "spans": [
            {
                "span_id": "a",
                "kind": "speech",
                "start_ms": 0,
                "end_ms": 8000,
                "raw_text": "hello there",
                "text": "hello there",
            }
        ],
        "turns": [],
    }
    ledger = port._reconstruct_ledger("m1", row)
    assert ledger.turns == []
    assert ledger.spans[0].speaker_hypothesis_id != "spk_9"


def test_reindex_replays_this_recordings_cached_voices(tmp_path, monkeypatch):
    import wave

    from loop.ingest import DIARIZER_VERSION
    from media.artifacts import ArtifactCache
    from media.pcm import write_pcm

    monkeypatch.setenv("QUOTIENT_TRANSCRIPT_CACHE_DIR", str(tmp_path / "cache"))
    source = tmp_path / "tone.wav"
    with wave.open(str(source), "w") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(16000)
        handle.writeframes(b"\x00\x10" * 16000)
    pcm_path = tmp_path / "tone.pcm"
    write_pcm(source, pcm_path)
    ArtifactCache.for_audio("me", "diarization", pcm_path.read_bytes(), DIARIZER_VERSION).put([[0, 1000, "spk_1"]])
    monkeypatch.setattr("loop.ingest.open_source", lambda key, **kwargs: (source, None))
    port = Port(None, None, None, None, tmp_path / "state.json")
    port._rows["m1"] = {"meeting_id": "m1", "subject": "me", "object_key": "uploads/x/a.wav", "status": "needs_review"}
    row = {
        "meeting_id": "m1",
        "subject": "me",
        "object_key": "uploads/x/a.wav",
        "source": {"kind": "audio"},
        "spans": [
            {
                "span_id": "a",
                "kind": "speech",
                "start_ms": 0,
                "end_ms": 1000,
                "raw_text": "hello there",
                "text": "hello there",
            }
        ],
        "turns": [],
    }
    ledger = port._reconstruct_ledger("m1", row)
    assert ledger.turns == [(0, 1000, "spk_1")]
    assert ledger.spans[0].speaker_hypothesis_id == "spk_1"


def test_reindex_diarizes_again_when_stored_turns_are_missing(tmp_path, monkeypatch):
    source = tmp_path / "tone.wav"
    source.write_bytes(b"RIFF")
    monkeypatch.setattr("loop.ingest.open_source", lambda key, **kwargs: (source, None))
    monkeypatch.setattr("media.pcm.write_pcm", lambda _src, dest, **_kwargs: dest.write_bytes(b"\x00\x00" * 16000))
    monkeypatch.setattr("media.diarize.diarize_pcm", lambda *_args, **_kwargs: [(0, 1000, "spk_0"), (1000, 2000, "spk_1")])
    port = Port(None, None, None, None, tmp_path / "state.json")
    port._rows["m1"] = {"meeting_id": "m1", "subject": "me", "object_key": "uploads/x/a.wav", "status": "needs_review"}
    port._find_cached_turns = lambda *_args, **_kwargs: []
    row = {
        "meeting_id": "m1",
        "subject": "me",
        "object_key": "uploads/x/a.wav",
        "source": {"kind": "audio"},
        "spans": [
            {
                "span_id": "a",
                "kind": "speech",
                "start_ms": 0,
                "end_ms": 1000,
                "raw_text": "hello there",
                "text": "hello there",
                "speaker_hypothesis_id": "spk_4",
            },
            {
                "span_id": "b",
                "kind": "speech",
                "start_ms": 1000,
                "end_ms": 2000,
                "raw_text": "and then",
                "text": "and then",
            },
        ],
        "turns": [],
    }
    ledger = port._reconstruct_ledger("m1", row)
    assert ledger.spans[0].speaker_hypothesis_id == "spk_4"
    assert ledger.spans[1].speaker_hypothesis_id is not None
    assert ledger.turns


def test_reindex_caches_a_fresh_diarization_and_keeps_the_existing_voice_ids(tmp_path, monkeypatch):
    import wave

    from media.pcm import write_pcm

    monkeypatch.setenv("QUOTIENT_TRANSCRIPT_CACHE_DIR", str(tmp_path / "cache"))
    source = tmp_path / "tone.wav"
    with wave.open(str(source), "w") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(16000)
        handle.writeframes(b"\x00\x10" * 32000)
    calls = {"n": 0}

    def diarize(*_args, **_kwargs):
        calls["n"] += 1
        return [(0, 1000, "spk_0"), (1000, 2000, "spk_1")]

    monkeypatch.setattr("loop.ingest.open_source", lambda key, **kwargs: (source, None))
    monkeypatch.setattr("media.diarize.diarize_pcm", diarize)
    port = Port(None, None, None, None, tmp_path / "state.json")
    port._rows["m1"] = {"meeting_id": "m1", "subject": "me", "object_key": "uploads/x/a.wav", "status": "needs_review"}
    row = {
        "meeting_id": "m1",
        "subject": "me",
        "object_key": "uploads/x/a.wav",
        "source": {"kind": "audio"},
        "spans": [
            {
                "span_id": "a",
                "kind": "speech",
                "start_ms": 0,
                "end_ms": 1000,
                "raw_text": "hello there",
                "text": "hello there",
                "speaker_hypothesis_id": "spk_4",
            },
            {
                "span_id": "b",
                "kind": "speech",
                "start_ms": 1000,
                "end_ms": 2000,
                "raw_text": "and then",
                "text": "and then",
            },
        ],
        "turns": [],
    }
    first = port._reconstruct_ledger("m1", row)
    assert calls["n"] == 1
    assert first.spans[0].speaker_hypothesis_id == "spk_4"
    second_voice = first.spans[1].speaker_hypothesis_id
    assert second_voice is not None
    second = port._reconstruct_ledger("m1", row)
    assert calls["n"] == 1
    assert second.spans[0].speaker_hypothesis_id == "spk_4"
    assert second.spans[1].speaker_hypothesis_id == second_voice
    assert second.turns


def test_a_cached_reindex_turn_lookup_still_honours_cancel(tmp_path, monkeypatch):
    import wave

    from errors import AnalysisCancelled
    from loop.ingest import DIARIZER_VERSION
    from media.artifacts import ArtifactCache
    from media.pcm import write_pcm as real_write

    monkeypatch.setenv("QUOTIENT_ENVIRONMENT", "local")
    monkeypatch.setenv("QUOTIENT_TRANSCRIPT_CACHE_DIR", str(tmp_path / "cache"))
    source = tmp_path / "tone.wav"
    with wave.open(str(source), "w") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(16000)
        handle.writeframes(b"\x00\x10" * 32000)
    pcm_path = tmp_path / "seed.pcm"
    real_write(source, pcm_path)
    ArtifactCache.for_audio("me", "diarization", pcm_path.read_bytes(), DIARIZER_VERSION).put([[0, 1000, "spk_0"]])

    port = Port(None, None, None, None, tmp_path / "state.json")
    port._rows["m1"] = {"meeting_id": "m1", "subject": "me", "object_key": "uploads/x/a.wav", "status": "needs_review"}
    monkeypatch.setattr("loop.ingest.open_source", lambda key, **kwargs: (source, None))

    def write_then_cancel(path, dest, **kwargs):
        real_write(path, dest, **kwargs)
        port._rows["m1"]["status"] = "cancelled"

    monkeypatch.setattr("media.pcm.write_pcm", write_then_cancel)
    with pytest.raises(AnalysisCancelled):
        port._find_cached_turns("m1", port._rows["m1"], [])


def test_a_fresh_reindex_diarization_still_honours_cancel(tmp_path, monkeypatch):
    import wave

    from errors import AnalysisCancelled

    source = tmp_path / "tone.wav"
    with wave.open(str(source), "w") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(16000)
        handle.writeframes(b"\x00\x10" * 32000)
    port = Port(None, None, None, None, tmp_path / "state.json")
    port._rows["m1"] = {"meeting_id": "m1", "subject": "me", "object_key": "uploads/x/a.wav", "status": "needs_review"}
    monkeypatch.setattr("loop.ingest.open_source", lambda key, **kwargs: (source, None))

    def diarize_then_cancel(*_args, **_kwargs):
        port._rows["m1"]["status"] = "cancelled"
        return [(0, 1000, "spk_0")]

    monkeypatch.setattr("media.diarize.diarize_pcm", diarize_then_cancel)
    with pytest.raises(AnalysisCancelled):
        port._diarize_missing_turns("m1", port._rows["m1"], [])
