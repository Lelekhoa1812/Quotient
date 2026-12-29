"""A finished meeting is not analysed again unless a reindex asked for it."""

from pathlib import Path

from quotient.port import Port


def _port(tmp_path: Path, status: str, *, reindexing: bool = False) -> Port:
    port = Port(None, None, None, None, tmp_path / "state.json")
    port._rows["m1"] = {
        "meeting_id": "m1",
        "subject": "me",
        "status": status,
        "revisions": [],
        "object_key": "uploads/x/a.mp4",
        "spans": [],
        "digest": {"title": "kept"},
        "context_names": [],
        "reindexing": reindexing,
    }
    return port


def test_a_ready_meeting_is_not_analysed_again(tmp_path):
    port = _port(tmp_path, "ready")
    ran = []
    port._run_meeting = lambda *args, **kwargs: ran.append(args)
    port._analyze("m1")
    assert ran == []
    assert port._rows["m1"]["status"] == "ready"
    assert port._rows["m1"]["digest"] == {"title": "kept"}


def test_a_needs_review_meeting_is_not_analysed_again(tmp_path):
    port = _port(tmp_path, "needs_review")
    ran = []
    port._run_meeting = lambda *args, **kwargs: ran.append(args)
    port._analyze("m1")
    assert ran == []
    assert port._rows["m1"]["status"] == "needs_review"


def test_a_rejected_portal_chart_does_not_fail_a_finished_analysis(tmp_path):
    from types import SimpleNamespace

    from graph.span import Span

    port = _port(tmp_path, "working")
    port._rows["m1"]["digest"] = None
    ledger = SimpleNamespace(
        meeting_id="m1",
        spans=[
            Span(
                id="s1",
                meeting_id="m1",
                kind="speech",
                start_ms=2000,
                end_ms=1000,
                raw_text="hi",
                speaker_hypothesis_id="spk_0",
            )
        ],
        cells={},
        observations=[],
        notes=[],
        screens=[],
        sightings=[],
        visual_identities=[],
        turns=[],
        known_names={},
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
        digest={"title": "kept"},
        artifacts={},
    )
    port._project(result, ledger)
    row = port._rows["m1"]
    assert row["status"] == "needs_review"
    assert row["digest"] == {"title": "kept"}
    assert row.get("charts") == []


def test_a_portal_chart_with_a_missing_span_time_does_not_fail_a_finished_analysis(tmp_path):
    from types import SimpleNamespace

    port = _port(tmp_path, "working")
    port._rows["m1"]["digest"] = None
    span = SimpleNamespace(
        id="s1",
        meeting_id="m1",
        kind="speech",
        start_ms=None,
        end_ms=1000,
        raw_text="hi",
        text="hi",
        coarse=False,
        overlap=False,
        session_id=None,
        speaker_hypothesis_id="spk_0",
    )
    ledger = SimpleNamespace(
        meeting_id="m1",
        spans=[span],
        cells={},
        observations=[],
        notes=[],
        screens=[],
        sightings=[],
        visual_identities=[],
        turns=[],
        known_names={},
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
        digest={"title": "kept"},
        artifacts={},
    )
    port._project(result, ledger)
    row = port._rows["m1"]
    assert row["status"] == "needs_review"
    assert row["digest"] == {"title": "kept"}
    assert row.get("charts") == []


def test_a_queued_claim_failure_keeps_its_sentence(tmp_path):
    port = _port(tmp_path, "queued")
    port._rows["m1"]["digest"] = None

    def boom(*_args, **_kwargs):
        port._fail("m1", "A queued claim entered the brief.")
        raise RuntimeError("a queued claim entered the brief")

    port._run_meeting = boom
    port._analyze("m1")
    assert port._rows["m1"]["status"] == "failed"
    assert port._rows["m1"]["failure_message"] == (
        "The analysis published a claim that still needs review. Start the analysis again."
    )


def test_a_cancelled_analysis_is_not_recorded_as_a_failure(tmp_path):
    from errors import AnalysisCancelled

    port = _port(tmp_path, "working")
    port._rows["m1"]["digest"] = None

    def stop(*_args, **_kwargs):
        raise AnalysisCancelled()

    port._run_meeting = stop
    port._analyze("m1")
    assert port._rows["m1"]["status"] != "failed"
    assert not port._rows["m1"].get("failure_message")


def test_a_cancelled_reindex_is_not_recorded_as_a_failed_reindex(tmp_path):
    from errors import AnalysisCancelled

    port = _port(tmp_path, "working", reindexing=True)
    port._rows["m1"]["previous_status"] = "needs_review"

    def stop(*_args, **_kwargs):
        raise AnalysisCancelled()

    port._run_meeting = stop
    port._analyze("m1")
    assert port._rows["m1"].get("reindex_error") in (None, "")
    assert port._rows["m1"]["status"] != "failed"
    assert "could not be completed" not in str(port._rows["m1"].get("progress_message") or "")


def test_a_reindex_still_runs_on_a_finished_meeting(tmp_path):
    port = _port(tmp_path, "queued", reindexing=True)
    ran = []
    port._run_meeting = lambda *args, **kwargs: ran.append((args, kwargs))
    port._analyze("m1")
    assert len(ran) == 1
    assert ran[0][1].get("reindex") is True
