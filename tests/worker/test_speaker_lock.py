from pathlib import Path
from types import SimpleNamespace

from graph.span import Span
from quotient.port import Port, apply_locked_names


def _port(tmp_path: Path) -> Port:
    port = Port(None, None, None, None, tmp_path / "state.json")
    port._rows["m1"] = {
        "meeting_id": "m1", "subject": "me", "status": "needs_review", "revisions": [],
        "spans": [
            {"span_id": "a", "speaker_hypothesis_id": "spk_0", "speaker_display": None},
            {"span_id": "b", "speaker_hypothesis_id": "spk_1", "speaker_display": None},
            {"span_id": "c", "speaker_hypothesis_id": "spk_0", "speaker_display": None},
        ],
    }
    return port


def test_a_name_given_to_a_voice_covers_all_its_lines_and_survives_a_rerun(tmp_path):
    port = _port(tmp_path)
    row = port.revise_speaker("m1", "me", "a", "hypothesis", "Priya Nair")
    assert [span["speaker_display"] for span in row["spans"]] == ["Priya Nair", None, "Priya Nair"]
    assert row["speaker_names"] == {"spk_0": "Priya Nair"}
    # A later analysis rebuilds the spans with whatever the model produced; the person's name wins.
    fresh = [
        {"span_id": "x", "speaker_hypothesis_id": "spk_0", "speaker_display": "Someone else"},
        {"span_id": "y", "speaker_hypothesis_id": "spk_1", "speaker_display": None},
    ]
    apply_locked_names(row, fresh)
    assert [span["speaker_display"] for span in fresh] == ["Priya Nair", None]


def test_a_typed_name_stays_on_the_same_person_when_voices_are_renumbered(tmp_path):
    port = _port(tmp_path)
    row = port._rows["m1"]
    row["speaker_names"] = {"spk_0": "Priya Nair"}
    row["turns"] = [[0, 5000, "spk_0"], [5000, 10000, "spk_1"]]
    row["spans"][0].update(start_ms=0, end_ms=5000)
    row["spans"][1].update(start_ms=5000, end_ms=10000)
    ledger = SimpleNamespace(
        spans=[
            Span(id="x", meeting_id="m1", kind="speech", start_ms=0, end_ms=5000, raw_text="hello", speaker_hypothesis_id="spk_1"),
            Span(id="y", meeting_id="m1", kind="speech", start_ms=5000, end_ms=10000, raw_text="hi", speaker_hypothesis_id="spk_0"),
        ],
        visual_identities=[],
        known_names={},
        turns=[(0, 5000, "spk_1"), (5000, 10000, "spk_0")],
    )
    port._apply_identity_state("m1", ledger)
    assert ledger.known_names.get("spk_1") == "Priya Nair"
    assert ledger.known_names.get("spk_0") != "Priya Nair"
    fresh = [
        {"span_id": "x", "speaker_hypothesis_id": "spk_1", "start_ms": 0, "end_ms": 5000, "speaker_display": None},
        {"span_id": "y", "speaker_hypothesis_id": "spk_0", "start_ms": 5000, "end_ms": 10000, "speaker_display": None},
    ]
    apply_locked_names(row, fresh)
    assert fresh[0]["speaker_display"] == "Priya Nair"
    assert fresh[1]["speaker_display"] is None


def test_a_merge_follows_the_same_people_when_voices_are_renumbered(tmp_path):
    port = _port(tmp_path)
    row = port._rows["m1"]
    row["speaker_merges"] = {"spk_1": "spk_0"}
    row["turns"] = [[0, 5000, "spk_0"], [5000, 10000, "spk_1"]]
    spans = [
        SimpleNamespace(speaker_hypothesis_id="spk_1", start_ms=0, end_ms=5000),
        SimpleNamespace(speaker_hypothesis_id="spk_0", start_ms=5000, end_ms=10000),
    ]
    ledger = SimpleNamespace(
        spans=spans,
        visual_identities=[],
        known_names={},
        turns=[(0, 5000, "spk_1"), (5000, 10000, "spk_0")],
    )
    port._apply_identity_state("m1", ledger)
    assert [span.speaker_hypothesis_id for span in spans] == ["spk_1", "spk_1"]


def test_a_copied_line_name_does_not_follow_a_reused_span_onto_another_person(tmp_path):
    port = _port(tmp_path)
    row = port._rows["m1"]
    row["spans"] = [
        {"span_id": "a", "speaker_hypothesis_id": "spk_0", "speaker_display": "Priya Nair", "start_ms": 0, "end_ms": 5000, "text": "hello", "raw_text": "hello", "kind": "speech"},
        {"span_id": "b", "speaker_hypothesis_id": "spk_1", "speaker_display": None, "start_ms": 5000, "end_ms": 10000, "text": "hi", "raw_text": "hi", "kind": "speech"},
    ]
    row["speaker_names"] = {"spk_0": "Priya Nair"}
    row["turns"] = [[0, 5000, "spk_0"], [5000, 10000, "spk_1"]]
    ledger = SimpleNamespace(
        meeting_id="m1",
        spans=[
            Span(id="a", meeting_id="m1", kind="speech", start_ms=5000, end_ms=10000, raw_text="hi", speaker_hypothesis_id="spk_0"),
            Span(id="b", meeting_id="m1", kind="speech", start_ms=0, end_ms=5000, raw_text="hello", speaker_hypothesis_id="spk_1"),
        ],
        turns=[(0, 5000, "spk_1"), (5000, 10000, "spk_0")],
        observations=[],
        notes=[],
        screens=[],
        sightings=[],
        visual_identities=[],
        anchor_date=None,
    )
    result = SimpleNamespace(
        status="needs_review",
        prompt_release="test",
        claims=[],
        review_queue=[],
        findings=[],
        synthesis=[],
        actions=[],
        disagreements=[],
        omissions=[],
        gaps=[],
        dimensions={},
        synthesis_omissions=[],
        digest=None,
        artifacts={},
    )
    port._project(result, ledger)
    displays = {span["span_id"]: span.get("speaker_display") for span in port._rows["m1"]["spans"]}
    assert displays["b"] == "Priya Nair"
    assert displays["a"] != "Priya Nair"


def test_a_one_line_rename_survives_when_reanalysis_changes_the_span_id(tmp_path):
    port = _port(tmp_path)
    row = port._rows["m1"]
    row["spans"] = [
        {"span_id": "old-a", "speaker_hypothesis_id": "hyp_guest", "speaker_display": "Guest", "start_ms": 0, "end_ms": 5000, "text": "hello", "raw_text": "hello", "kind": "speech"},
        {"span_id": "old-b", "speaker_hypothesis_id": "spk_1", "speaker_display": None, "start_ms": 5000, "end_ms": 10000, "text": "hi", "raw_text": "hi", "kind": "speech"},
    ]
    row["revisions"] = [{"span_id": "old-a", "scope": "span", "display_name": "Guest"}]
    row["turns"] = [[0, 5000, "spk_0"], [5000, 10000, "spk_1"]]
    ledger = SimpleNamespace(
        meeting_id="m1",
        spans=[
            Span(id="new-a", meeting_id="m1", kind="speech", start_ms=0, end_ms=5000, raw_text="hello", speaker_hypothesis_id="spk_0"),
            Span(id="new-b", meeting_id="m1", kind="speech", start_ms=5000, end_ms=10000, raw_text="hi", speaker_hypothesis_id="spk_1"),
        ],
        turns=[(0, 5000, "spk_0"), (5000, 10000, "spk_1")],
        observations=[],
        notes=[],
        screens=[],
        sightings=[],
        visual_identities=[],
        anchor_date=None,
    )
    result = SimpleNamespace(
        status="needs_review",
        prompt_release="test",
        claims=[],
        review_queue=[],
        findings=[],
        synthesis=[],
        actions=[],
        disagreements=[],
        omissions=[],
        gaps=[],
        dimensions={},
        synthesis_omissions=[],
        digest=None,
        artifacts={},
    )
    port._project(result, ledger)
    displays = {span["span_id"]: span.get("speaker_display") for span in port._rows["m1"]["spans"]}
    assert displays["new-a"] == "Guest"
    assert displays["new-b"] is None
    assert port._rows["m1"]["revisions"][0]["span_id"] == "new-a"


def test_renaming_one_line_does_not_lock_the_voice(tmp_path):
    port = _port(tmp_path)
    row = port.revise_speaker("m1", "me", "a", "span", "Guest")
    assert "speaker_names" not in row


def test_merging_two_voices_makes_one_voice_with_one_name(tmp_path):
    port = _port(tmp_path)
    port.revise_speaker("m1", "me", "b", "hypothesis", "Priya Nair")
    row = port.merge_speakers("m1", "me", "a", "b", "Priya Nair")
    assert {span["speaker_hypothesis_id"] for span in row["spans"]} == {"spk_0"}
    assert [span["speaker_display"] for span in row["spans"]] == ["Priya Nair"] * 3
    assert row["speaker_names"] == {"spk_0": "Priya Nair"}
