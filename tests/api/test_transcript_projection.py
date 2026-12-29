"""A transcript meeting projects without a recording: no playback, and the portal is told what it was made from."""

from quotient.graph.gate import page_graph, project_meeting, summary


def row(**extra):
    base = {
        "meeting_id": "m1", "subject": "me", "object_key": "uploads/t1/sync.md", "status": "ready",
        "spans": [], "claims": [], "findings": [], "synthesis": [], "actions": [], "disagreements": [], "omissions": [], "gaps": [],
        "none_in_transcript": [], "not_evaluated": [], "digest": None, "observations": [], "revisions": [],
    }
    base.update(extra)
    return base


def test_transcript_meeting_has_no_playback_and_carries_its_source():
    projected = project_meeting(row(source={"kind": "transcript", "format": "vtt", "timings": "estimated", "speakers": 3, "words": 900}, model_provider="groq"))
    assert projected["playback"] == "" and projected["graph"]["playback"] == ""
    assert projected["source"] == {"kind": "transcript", "format": "vtt", "timings": "estimated", "speakers": 3, "words": 900, "title": None, "truncated": False}
    paged, _ = page_graph(projected["graph"], 0, 50)
    assert paged["source"]["kind"] == "transcript" and paged["model_provider"] == "groq"
    assert summary(projected)["source"]["timings"] == "estimated" and summary(projected)["model_provider"] == "groq"
    assert projected["graph"]["captions"] is None  # estimated times must not become a caption file


def test_recording_meeting_is_unchanged():
    projected = project_meeting(row(object_key="uploads/t1/call.mp4"))
    assert projected["playback"] == "quotient://meetings/m1/media" and projected["source"] is None
    assert summary(projected)["model_provider"] is None and "source" not in summary(projected)


def test_a_stored_meeting_names_recorded_model_overrides_and_leaves_a_missing_one_empty():
    # Bugs vs Fixes
    # Bug: A stored meeting records model_overrides, but the projection omits them, so get_meeting cannot name the models the analysis was asked to use.
    # Fix: Keep requested slm and llm model ids, and leave a missing or empty override empty rather than inventing a default model.
    projected = project_meeting(row(object_key="uploads/t1/call.mp4", model_overrides={"slm": "poolside/laguna-xs-2.1", "llm": "nvidia/nemotron-3.5-super-vl-120b-a12b"}))
    assert projected["model_overrides"] == {"slm": "poolside/laguna-xs-2.1", "llm": "nvidia/nemotron-3.5-super-vl-120b-a12b"}
    assert summary(projected)["model_overrides"] == {"slm": "poolside/laguna-xs-2.1", "llm": "nvidia/nemotron-3.5-super-vl-120b-a12b"}
    empty = project_meeting(row(object_key="uploads/t1/call.mp4"))
    assert empty["model_overrides"] is None
    assert summary(empty)["model_overrides"] is None


def test_a_stored_meeting_with_no_recorded_provider_is_not_projected_as_nim():
    projected = project_meeting(row(object_key="uploads/t1/call.mp4"))
    assert projected["model_provider"] is None
    assert projected["graph"]["model_provider"] is None
    paged, _ = page_graph(projected["graph"], 0, 50)
    assert paged["model_provider"] is None
    assert summary(projected)["model_provider"] is None


def test_video_transcript_joins_screen_text_when_observations_are_missing():
    projected = project_meeting(
        row(
            object_key="uploads/t1/call.mp4",
            screens=[
                {
                    "id": "sc2",
                    "kind": "slide",
                    "title": "Second screen",
                    "text": "Later",
                    "details": "",
                    "start_ms": 4000,
                    "end_ms": 5000,
                },
                {
                    "id": "sc1",
                    "kind": "slide",
                    "title": "Friday",
                    "text": "Ship Friday",
                    "details": "",
                    "start_ms": 100,
                    "end_ms": 400,
                },
            ],
        )
    )
    assert projected["graph"]["raw_transcript"]["video"] == "Friday\nSecond screen"


def test_unknown_source_and_provider_values_are_not_passed_through():
    projected = project_meeting(row(source={"kind": "hacked"}, model_provider="<script>"))
    assert projected["source"] is None and projected["model_provider"] is None


def test_a_recorded_speech_family_is_projected_and_a_missing_one_is_not_fish():
    # Bugs vs Fixes
    # Bug: A stored meeting records speech_provider, but get_meeting omits it, so a Fish or ElevenLabs recording cannot name the transcription family that ran.
    # Fix: Project a known speech family, and leave a missing or unknown value empty rather than inventing Fish.
    projected = project_meeting(row(object_key="uploads/t1/call.mp4", speech_provider="elevenlabs"))
    assert projected["speech_provider"] == "elevenlabs"
    assert projected["graph"]["speech_provider"] == "elevenlabs"
    paged, _ = page_graph(projected["graph"], 0, 50)
    assert paged["speech_provider"] == "elevenlabs"
    assert summary(projected)["speech_provider"] == "elevenlabs"

    missing = project_meeting(row(object_key="uploads/t1/call.mp4"))
    assert missing["speech_provider"] is None
    assert missing["graph"]["speech_provider"] is None
    missing_page, _ = page_graph(missing["graph"], 0, 50)
    assert missing_page["speech_provider"] is None
    assert summary(missing)["speech_provider"] is None

    unknown = project_meeting(row(object_key="uploads/t1/call.mp4", speech_provider="<script>"))
    assert unknown["speech_provider"] is None


def test_an_upload_issued_without_a_task_belongs_only_to_the_person_it_was_issued_to():
    from quotient.mcp.jobs import issued_upload_id, owns_upload

    mine = f"uploads/{issued_upload_id('alice')}/notes.vtt"
    assert owns_upload("alice", None, mine)
    assert not owns_upload("bob", None, mine)
    assert owns_upload("bob", "task9", "uploads/task9/notes.vtt")  # the task's own key (the elicitation flow)
    assert not owns_upload("bob", "task9", "uploads/task8/notes.vtt")
    assert owns_upload("bob", None, "derivatives/sample.mp4")  # shared fixture keys stay usable
    assert not owns_upload("bob", None, "uploads/demo/call.mp4")
    assert not owns_upload("bob", None, "derivatives/AbCdEf-0.mp4")  # another meeting's playback copy


def test_a_queued_transcript_reports_pending_times_not_estimated_ones():
    from quotient.graph.gate import _source_view

    assert _source_view({"kind": "transcript", "format": "vtt", "timings": "pending"})["timings"] == "pending"
    assert _source_view({"kind": "transcript", "timings": "exact"})["timings"] == "exact"
    assert _source_view({"kind": "transcript"})["timings"] == "estimated"


def test_a_stored_meeting_names_recorded_context_on_the_graph_and_leaves_a_missing_one_empty():
    # Bugs vs Fixes
    # Bug: project_meeting names context on get_meeting, but the graph omits it, so read_graph and the graph resource cannot name the reference material the analysis was given.
    # Fix: Copy the cleaned context block onto the graph and the first page, strip storage keys, and leave a missing block empty.
    projected = project_meeting(
        row(
            object_key="uploads/t1/call.mp4",
            context={
                "purpose": "Review the interview workflow",
                "items": [
                    {
                        "name": "notes.md",
                        "status": "ready",
                        "reason": None,
                        "chars": 12,
                        "summary": "Interview notes",
                        "key": "uploads/secret/notes.md",
                    }
                ],
            },
            context_names=["Acme", "Kollab"],
        )
    )
    assert projected["context"]["purpose"] == "Review the interview workflow"
    assert projected["graph"]["context"] == projected["context"]
    assert "key" not in projected["graph"]["context"]["items"][0]
    paged, _ = page_graph(projected["graph"], 0, 50)
    assert paged["context"] == projected["context"]
    later, _ = page_graph(projected["graph"], 50, 50)
    assert "context" not in later

    empty = project_meeting(row(object_key="uploads/t1/call.mp4"))
    assert empty["context"] is None
    assert empty["graph"].get("context") in (None, {})
    missing_page, _ = page_graph(empty["graph"], 0, 50)
    assert missing_page.get("context") in (None, {})


def test_notes_about_unread_or_rerouted_video_frames_reach_every_reader():
    # Bugs vs Fixes
    # Bug: The worker records that frames could not be read, or were read by another service, but no surface shows it, and with no screens the note is joined into the video transcript as if it were on screen.
    # Fix: Name those notes on the graph, get_meeting, the first graph page, the partner graph and the brief, and keep them out of the video transcript.
    from quotient.export.project import render_local
    from quotient.public.graph import partner_graph

    note = "3 video frames could not be read, so on-screen text and names may be missing for those moments."
    observations = [
        {"id": "m1-note-frames-failed", "statement": note, "start_ms": None, "end_ms": None},
        {"id": "m1-obs-1", "statement": "A chart is shown.", "start_ms": 1000, "end_ms": 2000},
    ]
    digest = {"title": "Sync", "content_type": "meeting", "summary": [], "decisions": [], "actions": [], "open_questions": []}
    for extra in ({}, {"digest": digest}):
        projected = project_meeting(row(object_key="uploads/t1/call.mp4", observations=observations, **extra))
        assert projected["graph"]["visual_notes"] == [note]
        assert summary(projected)["visual_notes"] == [note]
        assert page_graph(projected["graph"], 0, 50)[0]["visual_notes"] == [note]
        assert partner_graph("j1", "ready", projected["graph"])["visual_notes"] == [note]
        assert projected["graph"]["raw_transcript"]["video"] == "A chart is shown."
        assert note in render_local("brief.html", projected)[1].decode()
    plain = project_meeting(row(object_key="uploads/t1/call.mp4"))
    assert plain["graph"]["visual_notes"] == [] and "visual_notes" not in summary(plain)
    assert "visual_notes" not in page_graph(plain["graph"], 0, 50)[0]
