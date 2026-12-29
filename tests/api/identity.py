"""Identities, screens and the stale flag reach the client; unknown shapes are cleaned, never trusted."""

from quotient.graph.gate import page_graph, project_meeting, summary


def _row(**extra):
    row = {
        "meeting_id": "m1", "subject": "me", "status": "ready", "object_key": "uploads/t/a.mp4",
        "spans": [
            {"span_id": "a", "kind": "speech", "start_ms": 0, "end_ms": 1000, "text": "hi", "raw_text": "hi", "speaker_hypothesis_id": "spk_0"},
            {"span_id": "b", "kind": "speech", "start_ms": 1000, "end_ms": 2000, "text": "yo", "raw_text": "yo", "speaker_hypothesis_id": "spk_1"},
        ],
    }
    row.update(extra)
    return row


def test_identities_reach_the_span_and_the_page_but_not_typed_names():
    projected = project_meeting(_row(identities={"spk_0": {"name": " Jason ", "source": "visual", "confidence": 0.8, "conflict": "Jay", "merged": ["spk_4"]}}))
    spans = {span["span_id"]: span for span in projected["graph"]["spans"]}
    assert spans["a"]["speaker_identity"] == "Jason" and spans["b"]["speaker_identity"] is None
    assert spans["a"]["speaker_display"] is None
    page, _ = page_graph(projected["graph"], 0, 50)
    assert page["identities"]["spk_0"]["conflict"] == "Jay" and page["identities"]["spk_0"]["merged"] == ["spk_4"]


def test_bad_identity_and_screen_rows_are_dropped_or_clamped():
    projected = project_meeting(
        _row(
            identities={"spk_0": {"name": "x" * 500, "source": "made-up", "confidence": "high"}, "spk_1": {"name": ""}, "spk_2": "junk", 7: {"name": "z"}},
            screens=[
                {"id": "s1", "kind": "slide", "title": "T", "text": "y" * 9000, "details": "d", "start_ms": 5, "end_ms": 9},
                {"kind": "slide", "start_ms": "x", "end_ms": 9},
                "junk",
            ],
        )
    )
    identities = projected["graph"]["identities"]
    assert list(identities) == ["spk_0"] and len(identities["spk_0"]["name"]) == 128
    assert identities["spk_0"]["source"] == "audio" and identities["spk_0"]["confidence"] == 0.0
    screens = projected["graph"]["screens"]
    assert len(screens) == 1 and len(screens[0]["text"]) == 4000


def test_a_stale_analysis_and_a_running_reindex_show_in_the_summary_only_when_they_matter():
    quiet = summary(project_meeting(_row(identity_revision=2, analysed_identity_revision=2)))
    assert "identity" not in quiet
    stale = summary(project_meeting(_row(identity_revision=3, analysed_identity_revision=2)))
    assert stale["identity"] == {"stale": True, "reindexing": False, "error": None}
    running = summary(project_meeting(_row(status="working", reindexing=True, identity_revision=3, analysed_identity_revision=2)))
    assert running["identity"]["reindexing"] is True
    failed = summary(project_meeting(_row(reindex_error="model unavailable", identity_revision=1, analysed_identity_revision=1)))
    assert failed["identity"]["error"] == "model unavailable"


def test_a_merged_voice_id_still_names_the_kept_person():
    projected = project_meeting(
        _row(
            identities={
                "spk_4": {"name": "Liam Le", "source": "visual", "confidence": 0.9, "merged": ["spk_0"]},
                "spk_8": {"name": "Bill Kollatos", "source": "visual", "confidence": 0.9, "merged": ["spk_10"]},
            },
            speaker_merges={"spk_0": "spk_4", "spk_10": "spk_8"},
            spans=[
                {"span_id": "a", "kind": "speech", "start_ms": 0, "end_ms": 1000, "text": "I'll try it independently", "raw_text": "I'll try it independently", "speaker_hypothesis_id": "spk_4"},
                {"span_id": "b", "kind": "speech", "start_ms": 1000, "end_ms": 2000, "text": "nine responses", "raw_text": "nine responses", "speaker_hypothesis_id": "spk_8"},
            ],
            claims=[
                {
                    "claim_id": "c1",
                    "kind": "commitment",
                    "status": "supported",
                    "text": "Speaker hypothesis spk_0 will try it independently.",
                    "citations": [{"span_id": "a", "quote": "I'll try it independently", "start_ms": 0, "end_ms": 1000}],
                },
                {
                    "claim_id": "c2",
                    "kind": "figure",
                    "status": "supported",
                    "text": "spk_10 received nine responses from ten interviews.",
                    "citations": [{"span_id": "b", "quote": "nine responses", "start_ms": 1000, "end_ms": 2000}],
                },
            ],
            findings=[
                {"finding_id": "f1", "dimension": "commitment", "stance": "supports", "text": "Spk_0 says they will try it themselves.", "claim_ids": ["c1"]},
            ],
            synthesis=[{"sentence_id": "s1", "text": "Spk_0 says they will try it themselves.", "finding_ids": ["f1"]}],
            digest={
                "title": "kept",
                "speakers": [{"id": "spk_4", "name": "Liam Le"}, {"id": "spk_8", "name": "Bill Kollatos"}],
                "actions": [{"task": "Provide the link", "assignee": "spk_0", "span_ids": ["a", "b"], "start_ms": 0}],
                "open_questions": [{"question": "Ready?", "asked_by": "spk_10", "asked_span_id": "b", "span_ids": ["b"], "answered": False}],
                "decisions": [],
                "summary": [{"text": "spk_0 will try it independently.", "span_ids": ["a"]}],
                "chapters": [],
                "disagreements": [{"topic": "Scope", "positions": [{"speaker": "spk_10", "position": "Keep it.", "span_ids": ["b"]}, {"speaker": "spk_0", "position": "Change it.", "span_ids": ["a"]}], "span_ids": ["a", "b"]}],
                "perspectives": [{"speaker": "spk_0", "position": "Try it.", "span_ids": ["a"]}],
                "key_figures": [],
                "risks": [],
                "concepts": [],
            },
            gaps=[{"span_ids": ["a"], "reason": "The incomplete line does not establish what spk_0 can do."}],
            synthesis_omissions=[{"finding_id": "f1", "reason": "spk_10 was not confirmed."}],
            charts=[{"id": "speakers", "rows": [{"label": "spk_0", "value": 1}]}],
        )
    )
    claims = {claim["claim_id"]: claim["text"] for claim in projected["graph"]["claims"]}
    assert claims["c1"] == "spk_4 will try it independently."
    assert claims["c2"] == "spk_8 received nine responses from ten interviews."
    assert projected["graph"]["findings"][0]["text"] == "Spk_4 says they will try it themselves."
    assert projected["graph"]["synthesis"][0]["text"] == "Spk_4 says they will try it themselves."
    digest = projected["graph"]["digest"]
    assert digest["summary"][0]["text"] == "spk_4 will try it independently."
    assert digest["actions"][0]["assignee"] == "spk_4"
    assert digest["open_questions"][0]["asked_by"] == "spk_8"
    assert digest["disagreements"][0]["positions"][0]["speaker"] == "spk_8"
    assert digest["disagreements"][0]["positions"][1]["speaker"] == "spk_4"
    assert digest["perspectives"][0]["speaker"] == "spk_4"
    assert projected["graph"]["gaps"][0]["reason"] == "The incomplete line does not establish what spk_4 can do."
    assert projected["graph"]["synthesis_omissions"][0]["reason"] == "spk_8 was not confirmed."
    assert projected["graph"]["charts"][0]["rows"][0]["label"] == "spk_4"
