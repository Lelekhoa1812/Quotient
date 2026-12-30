"""Publish gate, captions, and export resources."""

import json

from starlette.testclient import TestClient

from quotient.app import create_app
from quotient.export.captions import webvtt
from quotient.export.project import render_local
from quotient.graph.gate import project_meeting, summary
from quotient.worker.memory import MemoryPort

from conftest import open_session, published_graph, rpc


def _resource(client, headers, uri: str) -> dict:
    body = rpc(client, headers, "resources/read", {"uri": uri})
    return json.loads(body["result"]["contents"][0]["text"])


def test_brief_withholds_unresolved_claims_and_captions_use_source_time():
    text = "Ship the report by Friday."
    cues = webvtt(
        [
            {
                "span_id": "s1",
                "kind": "speech",
                "start_ms": 1000,
                "end_ms": 1000,
                "text": text,
            }
        ]
    )
    assert cues.startswith("WEBVTT\n")
    assert "00:00:01.000 --> 00:00:01.001" in cues
    assert text in cues

    mismatched = published_graph("m1")
    mismatched["claims"].append(
        {
            "claim_id": "c2",
            "kind": "figure",
            "status": "supported",
            "text": "The budget increased 15%.",
            "origin": "model",
            "citations": [
                {
                    "quote": "15%",
                    "span_id": "s1",
                    "relation": "mentions",
                    "char_start": 0,
                    "char_end": 3,
                    "start_ms": 1000,
                    "end_ms": 4000,
                }
            ],
        }
    )
    projected = project_meeting({"meeting_id": "m1", "status": "ready", "prompt_release": "bad\nprompt", **mismatched})
    assert projected["status"] == "needs_review"
    assert projected["brief"]["withheld"] is True
    assert projected["prompt_release"] is None
    assert projected["brief"]["findings"] == []
    assert "15%" not in json.dumps(projected["brief"])
    assert projected["review"]["counts"]["unresolved"] == 1

    port = MemoryPort()
    app = create_app(auth_bypass=True, port=port, environ={})
    with TestClient(app) as client:
        headers = open_session(client)
        created = rpc(
            client,
            headers,
            "tools/call",
            {
                "name": "submit_meeting",
                "arguments": {"object_key": "media/slice.mp4"},
                "task": {},
            },
        )
        task_id = created["result"]["task"]["taskId"]
        viewed = rpc(client, headers, "tasks/get", {"taskId": task_id})
        meeting_id = viewed["result"]["statusMessage"].split(" ", 2)[1]
        graph = published_graph(meeting_id)
        graph["claims"].append(
            {
                "claim_id": "c-open",
                "kind": "figure",
                "status": "unresolved",
                "text": "The budget increased 15%.",
                "origin": "model",
                "citations": [],
            }
        )
        port.settle(meeting_id, status="ready", graph=graph, prompt_release="registry-1")
        brief = _resource(client, headers, f"quotient://meetings/{meeting_id}/brief")
        review = _resource(client, headers, f"quotient://meetings/{meeting_id}/review")
        assert brief["withheld"] is True
        assert "15%" not in json.dumps(brief)
        assert review["claims"][0]["text"] == "The budget increased 15%."
        captions = rpc(
            client,
            headers,
            "resources/read",
            {"uri": f"quotient://meetings/{meeting_id}/exports/captions.vtt"},
        )
        assert "WEBVTT" in captions["result"]["contents"][0]["text"]
        burned = rpc(
            client,
            headers,
            "resources/read",
            {"uri": f"quotient://meetings/{meeting_id}/exports/burned.mp4"},
        )
        assert burned["error"]["code"] == -32002
        pdf = rpc(
            client,
            headers,
            "resources/read",
            {"uri": f"quotient://meetings/{meeting_id}/exports/brief.pdf"},
        )
        import base64

        blob = base64.b64decode(pdf["result"]["contents"][0]["blob"])
        assert blob.startswith(b"%PDF")
        assert b"15%" not in blob


def test_brief_exports_render_markdown_and_mermaid():
    prose = "The service split is <script>alert(1)</script>."
    flow = f"""{prose}

```mermaid
flowchart TD
  A[API] --> B[Store]
```
"""
    other = """```mermaid
classDiagram
  ClassA <|-- ClassB
```
"""
    brief = {
        "playback": "meetings/m1",
        "withheld": False,
        "dimensions": [],
        "synthesis": [
            {"text": flow, "playback": "meetings/m1?t=1"},
            {"text": other, "playback": "meetings/m1?t=2"},
        ],
        "actions": [],
        "omissions": [],
    }
    projected = {"brief": brief, "graph": {"actions": [], "spans": []}}
    mime, html_bytes = render_local("brief.html", projected)
    page = html_bytes.decode()
    assert mime.startswith("text/html")
    assert "<svg" in page
    assert "API" in page
    assert "Store" in page
    assert 'class="mermaid"' in page
    assert "classDiagram" in page
    assert "mermaid.min.js" in page
    assert 'integrity="sha384-1ggI9FC3CkghppRD/XCR4aD+jp4DxwXlJIW0wxhyTLNKuiZEW3c4BwcjKXl0iVAJ"' in page
    assert 'crossorigin="anonymous"' in page
    assert "<script>alert" not in page
    assert "&lt;script&gt;" in page
    _pdf_mime, pdf = render_local("brief.pdf", projected)
    assert pdf.startswith(b"%PDF")
    assert b"API" in pdf
    assert b"Store" in pdf
    assert b"classDiagram" in pdf
    assert b"none_in_transcript" not in pdf
    assert b"meetings/m1?t=" not in pdf
    assert b"At 0:00" in pdf
    assert b"Brief" in pdf


def test_media_resource_uses_owner_scoped_short_lived_url():
    class MediaPort(MemoryPort):
        def media_url(self, meeting_id: str, subject: str) -> str | None:
            if self.meeting(meeting_id, subject) is None:
                return None
            return "http://127.0.0.1:9000/axion-meeting-local/source.mp4?signature=test"

    port = MediaPort()
    app = create_app(auth_bypass=True, port=port, environ={})
    with TestClient(app) as client:
        headers = open_session(client)
        created = rpc(client, headers, "tools/call", {
            "name": "submit_meeting",
            "arguments": {"object_key": "derivatives/source.mp4"},
            "task": {},
        })
        task_id = created["result"]["task"]["taskId"]
        status = rpc(client, headers, "tasks/get", {"taskId": task_id})
        meeting_id = status["result"]["statusMessage"].split(" ", 2)[1]
        graph = _resource(client, headers, f"quotient://meetings/{meeting_id}/graph")
        assert graph["playback"] == f"quotient://meetings/{meeting_id}/media"
        media = rpc(client, headers, "resources/read", {"uri": graph["playback"]})
        content = media["result"]["contents"][0]
        assert content["mimeType"] == "video/mp4"
        assert content["text"].startswith("http://127.0.0.1:9000/")


def test_review_projection_preserves_worker_priority_order():
    source = published_graph("m-order")
    source["claims"] = [
        {
            "claim_id": claim_id,
            "kind": "observation",
            "status": "unresolved",
            "text": claim_id,
            "origin": "model",
            "citations": [],
        }
        for claim_id in ("c-first-extracted", "c-high-priority")
    ]
    source["review_queue"] = ["c-high-priority", "c-first-extracted"]
    projected = project_meeting({"meeting_id": "m-order", "status": "needs_review", **source})
    assert [claim["claim_id"] for claim in projected["review"]["claims"]] == [
        "c-high-priority",
        "c-first-extracted",
    ]


def test_meeting_summary_keeps_the_last_analysis_phase_after_restart():
    projected = project_meeting(
        {
            "meeting_id": "m-progress",
            "status": "needs_review",
            "progress_message": "Analysis complete; this meeting needs review.",
        }
    )
    assert summary(projected)["progress_message"] == "Analysis complete; this meeting needs review."


def test_uncovered_speech_is_listed_as_a_gap():
    graph = published_graph("m-left")
    graph["spans"].append(
        {
            "span_id": "s2",
            "meeting_id": "m-left",
            "kind": "speech",
            "start_ms": 4000,
            "end_ms": 5000,
            "raw_text": "right i don't know whether it's one project or multiple",
            "text": "right i don't know whether it's one project or multiple",
            "coarse": False,
            "overlap": False,
            "speaker_hypothesis_id": "h1",
        }
    )
    projected = project_meeting({"meeting_id": "m-left", "status": "ready", "prompt_release": "r", **graph})
    leftover = [gap for gap in projected["graph"]["gaps"] if "s2" in gap["span_ids"]]
    assert leftover, projected["graph"]["gaps"]
    assert projected["status"] == "needs_review"


def test_transcript_gaps_are_exposed_and_downgrade_ready_status():
    source = published_graph("m-gap")
    source["gaps"] = [{"span_ids": ["s1", "foreign"], "reason": "Extraction needs a human check."}]
    projected = project_meeting({"meeting_id": "m-gap", "status": "ready", **source})
    assert projected["status"] == "needs_review"
    assert projected["brief"]["withheld"] is True
    assert projected["graph"]["gaps"] == [{"gap_id": "gap-1", "span_ids": ["s1"], "reason": "Extraction needs a human check."}]


def test_dimension_states_separate_absent_held_and_not_evaluated():
    graph = published_graph("m1")
    graph["findings"].append(
        {
            "finding_id": "f-risk",
            "dimension": "risk",
            "stance": "supports",
            "text": "Weather may delay the pilot.",
            "claim_ids": ["c-held"],
        }
    )
    graph["claims"].append(
        {"claim_id": "c-held", "kind": "decision", "status": "unresolved", "text": "Weather may delay it.", "origin": "model", "citations": []}
    )
    projected = project_meeting(
        {"meeting_id": "m1", "status": "ready", "prompt_release": "r", "not_evaluated": ["commitment"], **graph}
    )
    states = {row["dimension"]: row for row in projected["graph"]["dimensions"]}
    assert states["decision"]["state"] == "findings"
    assert states["commitment"]["state"] == "not_evaluated"
    assert states["risk"]["state"] == "none_in_transcript"
    assert states["risk"]["held_findings"] == 1
    assert states["question"]["state"] == "none_in_transcript"
    assert states["question"]["held_findings"] == 0
    assert projected["status"] == "needs_review"


def test_visual_dimensions_are_not_absent_when_screens_exist():
    graph = published_graph("m1")
    graph["screens"] = [
        {
            "id": "scr-1",
            "kind": "slide",
            "title": "Roadmap",
            "text": "Ship the report by Friday.",
            "details": "",
            "start_ms": 1000,
            "end_ms": 4000,
        }
    ]
    projected = project_meeting({"meeting_id": "m1", "status": "ready", "prompt_release": "r", **graph})
    states = {row["dimension"]: row["state"] for row in projected["graph"]["dimensions"]}
    assert states["decision"] == "findings"
    assert states["cross_modal"] == "not_evaluated"
    assert states["documentary"] == "not_evaluated"
    assert projected["status"] == "needs_review"


def test_a_not_evaluated_lens_alone_prevents_ready():
    graph = published_graph("m1")
    clean = project_meeting({"meeting_id": "m1", "status": "ready", "prompt_release": "r", **graph})
    blocked = project_meeting(
        {"meeting_id": "m1", "status": "ready", "prompt_release": "r", "not_evaluated": ["risk"], **graph}
    )
    assert clean["status"] == "ready"
    assert blocked["status"] == "needs_review"


def test_actions_csv_neutralises_spreadsheet_formulas():
    from quotient.export.project import _csv

    rows = [{"action_id": "a1", "statement": '=HYPERLINK("http://evil","x")', "owner_display": "@alex", "acceptance": "proposed", "due_kind": "none", "due_surface": None}]
    text = _csv(rows)
    body = text.splitlines()[1]
    assert "'=HYPERLINK" in body and "'@alex" in body
    assert not any(line.startswith(("=", "+", "-", "@")) for line in text.splitlines()[1:])


def test_downloaded_action_lists_name_the_settled_person():
    import io
    import zipfile

    graph = published_graph("m1")
    graph["spans"][0]["speaker_hypothesis_id"] = "spk_8"
    graph["spans"][0]["speaker_display"] = "Bill Kollatos"
    graph["actions"] = [
        {
            "action_id": "a1",
            "statement": "Spk_8 wants to see screens and manuals.",
            "owner_span_id": None,
            "agreement_span_id": "s1",
            "due_kind": "none",
            "due_surface": None,
            "due_date": None,
            "anchor_date": None,
            "claim_ids": [],
            "origin": "model",
            "acceptance": "proposed",
        },
        {
            "action_id": "a2",
            "statement": "spk_8 wants Maddie to tell spk_8 what Maddie likes and dislikes.",
            "owner_span_id": None,
            "agreement_span_id": "s1",
            "due_kind": "none",
            "due_surface": None,
            "due_date": None,
            "anchor_date": None,
            "claim_ids": [],
            "origin": "model",
            "acceptance": "proposed",
        },
        {
            "action_id": "a3",
            "statement": "spk_1 will send the quote.",
            "owner_span_id": None,
            "agreement_span_id": "s1",
            "due_kind": "none",
            "due_surface": None,
            "due_date": None,
            "anchor_date": None,
            "claim_ids": [],
            "origin": "model",
            "acceptance": "proposed",
        },
    ]
    projected = project_meeting({"meeting_id": "m1", "status": "ready", "prompt_release": "r", **graph})
    _, csv_body = render_local("actions.csv", projected)
    csv_text = csv_body.decode()
    assert "Bill Kollatos wants to see screens and manuals." in csv_text
    assert "Bill Kollatos wants Maddie to tell Bill Kollatos what Maddie likes and dislikes." in csv_text
    assert "Speaker 2 will send the quote." in csv_text
    assert "spk_" not in csv_text.lower()
    _, xlsx_body = render_local("actions.xlsx", projected)
    with zipfile.ZipFile(io.BytesIO(xlsx_body)) as archive:
        sheet = archive.read("xl/worksheets/sheet1.xml").decode()
    assert "Bill Kollatos wants to see screens and manuals." in sheet
    assert "spk_" not in sheet.lower()


def test_a_brief_without_a_digest_names_the_settled_person():
    graph = published_graph("m1")
    graph["spans"][0]["speaker_hypothesis_id"] = "spk_8"
    graph["spans"][0]["speaker_display"] = "Bill Kollatos"
    graph["synthesis"][0]["text"] = "Spk_8 wants a list of questions and wants to send them."
    graph["actions"][0]["statement"] = "spk_1 will send the quote."
    graph["actions"][0]["acceptance"] = "accepted"
    projected = project_meeting({"meeting_id": "m1", "status": "ready", "prompt_release": "r", **graph})
    assert projected["graph"].get("digest") in (None, {})
    _, html_body = render_local("brief.html", projected)
    page = html_body.decode()
    assert "Bill Kollatos wants a list of questions and wants to send them." in page
    assert "Speaker 2 will send the quote." in page
    assert "spk_" not in page.lower()
    _, pdf_body = render_local("brief.pdf", projected)
    assert b"Bill Kollatos wants a list of questions and wants to send them." in pdf_body
    assert b"spk_" not in pdf_body.lower()


def test_failed_meetings_report_a_sanitised_reason_and_old_leaky_rows_are_masked():
    leaky = {"meeting_id": "m1", "status": "failed", "failure_message": "CalledProcessError: Command ['ffprobe', '/Users/x/a.mp4']"}
    projected = project_meeting(leaky)
    assert "failure_message" in summary(projected)
    assert "/Users" not in summary(projected)["failure_message"]
    assert "ffprobe" not in summary(projected)["failure_message"]
    plain = project_meeting({"meeting_id": "m2", "status": "failed", "failure_message": "The recording could not be found."})
    assert summary(plain)["failure_message"] == "The recording could not be found."
    ok = project_meeting({"meeting_id": "m3", "status": "queued"})
    assert "failure_message" not in summary(ok)


def test_downloads_of_a_meeting_needing_review_carry_the_confirmed_brief_under_a_partial_notice():
    graph = published_graph("m1")
    graph["claims"].append(
        {"claim_id": "c-held", "kind": "decision", "status": "unresolved", "text": "Maybe move to Monday.", "origin": "model", "citations": []}
    )
    projected = project_meeting({"meeting_id": "m1", "status": "ready", "prompt_release": "r", **graph})
    assert projected["status"] == "needs_review" and projected["brief"]["withheld"] is True  # the MCP contract is unchanged

    _, html_body = render_local("brief.html", projected)
    page = html_body.decode()
    assert "Partial brief" in page and "1 other statements" in page
    assert "The group decided to ship the report by Friday." in page
    assert "Maybe move to Monday." not in page  # nothing unconfirmed is added

    _, pdf_body = render_local("brief.pdf", projected)
    assert b"Partial brief" in pdf_body and len(pdf_body) > 1200

    ready = project_meeting({"meeting_id": "m2", "status": "ready", "prompt_release": "r", **published_graph("m2")})
    assert "Partial brief" not in render_local("brief.html", ready)[1].decode()

    nothing = project_meeting({"meeting_id": "m3", "status": "needs_review", "prompt_release": "r"})
    assert "The brief is withheld" in render_local("brief.html", nothing)[1].decode()


def test_a_digest_brief_of_a_meeting_needing_review_carries_the_partial_notice():
    graph = published_graph("m-digest-partial")
    graph["claims"].append(
        {"claim_id": "c-held", "kind": "decision", "status": "unresolved", "text": "Maybe move to Monday.", "origin": "model", "citations": []}
    )
    graph["digest"] = {
        "title": "Friday ship",
        "content_type": "meeting",
        "summary": [{"text": "The group will ship on Friday.", "span_ids": ["s1"]}],
        "decisions": [{"statement": "Ship on Friday.", "span_ids": ["s1"]}],
        "actions": [],
        "open_questions": [],
    }
    projected = project_meeting({"meeting_id": "m-digest-partial", "status": "ready", "prompt_release": "r", **graph})
    assert projected["status"] == "needs_review"
    assert isinstance(projected["graph"].get("digest"), dict)

    _, html_body = render_local("brief.html", projected)
    page = html_body.decode()
    assert "Partial brief" in page
    assert "The group will ship on Friday." in page
    assert "Maybe move to Monday." not in page

    _, pdf_body = render_local("brief.pdf", projected)
    assert b"Partial brief" in pdf_body

    ready_graph = published_graph("m-digest-ready")
    ready_graph["digest"] = graph["digest"]
    ready = project_meeting({"meeting_id": "m-digest-ready", "status": "ready", "prompt_release": "r", **ready_graph})
    assert ready["status"] == "ready"
    assert "Partial brief" not in render_local("brief.html", ready)[1].decode()


def test_a_partial_brief_counts_only_statements_the_overview_leaves_out():
    graph = published_graph("m-left-out")
    spoken = "Ship the report by Friday."
    graph["claims"].append(
        {
            "claim_id": "c-likely",
            "kind": "figure",
            "status": "unresolved",
            "confidence": "likely",
            "text": "Three of ten inputs have been received.",
            "origin": "model",
            "citations": [
                {
                    "quote": spoken,
                    "span_id": "s1",
                    "relation": "entails",
                    "char_start": 0,
                    "char_end": len(spoken),
                    "start_ms": 1000,
                    "end_ms": 4000,
                }
            ],
        }
    )
    graph["claims"].append(
        {"claim_id": "c-held", "kind": "decision", "status": "unresolved", "text": "Maybe move to Monday.", "origin": "model", "citations": []}
    )
    graph["digest"] = {
        "title": "Friday ship",
        "content_type": "meeting",
        "summary": [{"text": "The group will ship on Friday.", "span_ids": ["s1"]}],
        "decisions": [{"statement": "Ship on Friday.", "span_ids": ["s1"]}],
        "actions": [],
        "open_questions": [],
    }
    projected = project_meeting({"meeting_id": "m-left-out", "status": "ready", "prompt_release": "r", **graph})
    assert projected["status"] == "needs_review"
    likely = [claim for claim in projected["graph"]["claims"] if claim.get("claim_id") == "c-likely"]
    assert likely and likely[0]["confidence"] == "likely"
    assert sum(projected["review_counts"].values()) == 2

    page = render_local("brief.html", projected)[1].decode()
    assert "Partial brief" in page
    assert "1 other statements were left out because they could not be confirmed." in page
    assert "2 other statements" not in page
    assert "Maybe move to Monday." not in page

    no_digest = dict(graph)
    no_digest.pop("digest")
    plain = project_meeting({"meeting_id": "m-left-out", "status": "ready", "prompt_release": "r", **no_digest})
    plain_page = render_local("brief.html", plain)[1].decode()
    assert "1 other statements were left out because they could not be confirmed." in plain_page
    assert "2 other statements" not in plain_page


def test_a_partial_digest_brief_does_not_claim_only_confirmed_points_when_likely_items_are_included():
    graph = published_graph("m-likely-brief")
    graph["claims"].append(
        {"claim_id": "c-held", "kind": "decision", "status": "unresolved", "text": "Maybe move to Monday.", "origin": "model", "citations": []}
    )
    graph["digest"] = {
        "title": "Friday ship",
        "content_type": "meeting",
        "summary": [
            {"text": "The group will ship on Friday.", "span_ids": ["s1"], "basis": "confirmed"},
            {"text": "The local worker stalled the demonstration.", "span_ids": ["s1"], "basis": "likely"},
        ],
        "decisions": [{"statement": "Ship on Friday.", "span_ids": ["s1"], "basis": "confirmed"}],
        "actions": [],
        "open_questions": [],
    }
    projected = project_meeting({"meeting_id": "m-likely-brief", "status": "ready", "prompt_release": "r", **graph})
    assert projected["status"] == "needs_review"
    page = render_local("brief.html", projected)[1].decode()
    assert "Partial brief" in page
    assert "[likely]" in page
    assert "The local worker stalled the demonstration." in page
    assert "only includes points that were confirmed" not in page
    assert "confirmed points and points marked likely" in page

    confirmed_only = dict(graph)
    confirmed_only["digest"] = {
        **graph["digest"],
        "summary": [{"text": "The group will ship on Friday.", "span_ids": ["s1"], "basis": "confirmed"}],
    }
    confirmed = project_meeting({"meeting_id": "m-likely-brief", "status": "ready", "prompt_release": "r", **confirmed_only})
    confirmed_page = render_local("brief.html", confirmed)[1].decode()
    assert "only includes points that were confirmed" in confirmed_page
    assert "The local worker stalled the demonstration." not in confirmed_page
    assert "confirmed points and points marked likely" not in confirmed_page


def test_a_digest_brief_names_unevaluated_visual_lenses_as_not_analysed():
    graph = published_graph("m-uneval-brief")
    graph["screens"] = [
        {
            "id": "scr-1",
            "kind": "slide",
            "title": "Roadmap",
            "text": "Ship the report by Friday.",
            "details": "",
            "start_ms": 1000,
            "end_ms": 4000,
        }
    ]
    graph["digest"] = {
        "title": "Friday ship",
        "content_type": "meeting",
        "summary": [{"text": "The group will ship on Friday.", "span_ids": ["s1"], "basis": "confirmed"}],
        "decisions": [{"statement": "Ship on Friday.", "span_ids": ["s1"], "basis": "confirmed"}],
        "actions": [],
        "open_questions": [],
    }
    projected = project_meeting({"meeting_id": "m-uneval-brief", "status": "ready", "prompt_release": "r", **graph})
    states = {row["dimension"]: row["state"] for row in projected["graph"]["dimensions"]}
    assert states["cross_modal"] == "not_evaluated"
    assert states["documentary"] == "not_evaluated"

    page = render_local("brief.html", projected)[1].decode()
    assert "Not analysed: Audio and video, Documents mentioned." in page
    assert "Not mentioned" not in page
    pdf = render_local("brief.pdf", projected)[1]
    assert b"Not analysed: Audio and video, Documents mentioned." in pdf

    plain = published_graph("m-uneval-brief")
    plain["digest"] = graph["digest"]
    readyish = project_meeting({"meeting_id": "m-uneval-brief", "status": "ready", "prompt_release": "r", **plain})
    silent = render_local("brief.html", readyish)[1].decode()
    assert "Not analysed:" not in silent


def test_a_downloaded_brief_names_the_recorded_context_the_analysis_was_given():
    graph = published_graph("m-context-brief")
    context = {
        "purpose": "Q3 pricing review",
        "items": [
            {"name": "notes.md", "status": "ready"},
            {"name": "deck.pdf", "status": "skipped", "reason": "Unsupported file."},
        ],
    }
    digest = {
        "title": "Friday ship",
        "content_type": "meeting",
        "summary": [{"text": "The group will ship on Friday.", "span_ids": ["s1"], "basis": "confirmed"}],
        "decisions": [],
        "actions": [],
        "open_questions": [],
    }
    row = {"meeting_id": "m-context-brief", "status": "ready", "prompt_release": "r", "context_names": ["Kollab"], **graph}
    expected = (
        "Context used as reference, not as something said in the meeting.",
        "The meeting was described as: Q3 pricing review",
        "The meeting was given these names: Kollab",
        "notes.md: Used",
        "deck.pdf: Skipped, Unsupported file.",
    )
    for extra in ({}, {"digest": digest}):
        projected = project_meeting({**row, **extra, "context": context})
        page = render_local("brief.html", projected)[1].decode()
        for line in expected:
            assert line in page
        pdf = render_local("brief.pdf", projected)[1]
        for line in expected:
            assert line.encode() in pdf

        plain = project_meeting({**row, **extra, "context_names": []})
        assert "Context used" not in render_local("brief.html", plain)[1].decode()
        assert b"Context used" not in render_local("brief.pdf", plain)[1]


def test_overlapping_caption_cues_never_share_screen_time():
    spans = [
        {"span_id": "a", "kind": "speech", "start_ms": 0, "end_ms": 5738, "text": "first line"},
        {"span_id": "b", "kind": "speech", "start_ms": 3000, "end_ms": 6438, "text": "second line"},
        {"span_id": "c", "kind": "speech", "start_ms": 3000, "end_ms": 4000, "text": "simultaneous"},
        {"span_id": "d", "kind": "speech", "start_ms": 9000, "end_ms": 10000, "text": "later"},
    ]
    cues = webvtt(spans)
    assert "00:00:00.000 --> 00:00:03.000" in cues  # cut where the next cue starts
    assert "00:00:03.000 --> 00:00:06.438" in cues  # cues that start together keep their own end
    assert "00:00:09.000 --> 00:00:10.000" in cues  # no overlap, untouched


def test_summary_offers_a_readable_source_name_but_never_a_path_or_generated_copy_name():
    named = project_meeting({"meeting_id": "m1", "status": "queued", "object_key": "derivatives/Quarterly_review-2026.mp4"})
    assert summary(named)["source_name"] == "Quarterly review 2026"
    copy = project_meeting({"meeting_id": "m2", "status": "queued", "object_key": "derivatives/AbCdEf-0.mp4"})
    assert "source_name" not in summary(copy)
    assert "source_name" not in summary(project_meeting({"meeting_id": "m3", "status": "queued"}))


def test_digest_items_are_rechecked_against_this_meetings_spans_and_captions_are_offered():
    graph = published_graph("m1")
    graph["digest"] = {
        "content_type": "meeting",
        "title": "Report",
        "summary": [
            {"text": "The report ships Friday.", "span_ids": ["s1"], "basis": "confirmed", "start_ms": 1000},
            {"text": "Ghost sentence.", "span_ids": ["gone"], "basis": "transcript", "start_ms": 0},
        ],
        "key_figures": [{"value": "Friday", "what": "due", "span_id": "gone", "start_ms": 0}],
        "diagram": {"kind": "flowchart", "title": "x", "mermaid": "flowchart LR\\n A-->B", "span_ids": ["gone"]},
    }
    projected = project_meeting({"meeting_id": "m1", "status": "ready", "prompt_release": "r", **graph})
    digest = projected["graph"]["digest"]
    assert [row["text"] for row in digest["summary"]] == ["The report ships Friday."]
    assert digest["key_figures"] == [] and digest["diagram"] is None
    assert digest["decisions"] == [] and digest["chapters"] == []
    assert projected["graph"]["captions"] == "quotient://meetings/m1/exports/captions.vtt"
    assert projected["graph"]["playback"] == "meetings/m1"


def test_meeting_without_digest_projects_none():
    projected = project_meeting({"meeting_id": "m1", "status": "ready", "prompt_release": "r", **published_graph("m1")})
    assert projected["graph"]["digest"] is None


def test_confirmed_figure_claims_appear_when_the_digest_omitted_them():
    graph = published_graph("m1")
    spoken = "or ten interviews and i've only got a nine back"
    graph["spans"].append(
        {
            "span_id": "s2",
            "meeting_id": "m1",
            "kind": "speech",
            "start_ms": 5000,
            "end_ms": 8000,
            "raw_text": spoken,
            "text": spoken,
            "coarse": False,
            "overlap": False,
            "speaker_hypothesis_id": "h1",
        }
    )
    graph["claims"].append(
        {
            "claim_id": "c-fig",
            "kind": "figure",
            "status": "supported",
            "text": "Nine responses came back from ten interviews.",
            "origin": "model",
            "citations": [
                {
                    "quote": spoken,
                    "span_id": "s2",
                    "relation": "entails",
                    "char_start": 0,
                    "char_end": len(spoken),
                    "start_ms": 5000,
                    "end_ms": 8000,
                }
            ],
        }
    )
    graph["digest"] = {
        "content_type": "meeting",
        "title": "Report",
        "summary": [{"text": "The report ships Friday.", "span_ids": ["s1"], "basis": "confirmed", "start_ms": 1000}],
        "key_figures": [],
    }
    projected = project_meeting({"meeting_id": "m1", "status": "ready", "prompt_release": "r", **graph})
    figures = projected["graph"]["digest"]["key_figures"]
    assert [row["span_id"] for row in figures] == ["s2"]
    assert figures[0]["value"] == spoken
    assert figures[0]["what"] == "Nine responses came back from ten interviews."


def test_a_variant_figure_claim_is_not_listed_on_the_walkaway():
    graph = published_graph("m1")
    spoken = "it might be one question it might be fifty questions"
    graph["spans"].append(
        {
            "span_id": "s2",
            "meeting_id": "m1",
            "kind": "speech",
            "start_ms": 5000,
            "end_ms": 8000,
            "raw_text": spoken,
            "text": spoken,
            "coarse": False,
            "overlap": False,
            "speaker_hypothesis_id": "h1",
        }
    )
    graph["claims"].append(
        {
            "claim_id": "c-var",
            "kind": "figure",
            "status": "supported",
            "text": "One job might involve one question or fifty questions.",
            "origin": "model",
            "citations": [
                {
                    "quote": spoken,
                    "span_id": "s2",
                    "relation": "entails",
                    "char_start": 0,
                    "char_end": len(spoken),
                    "start_ms": 5000,
                    "end_ms": 8000,
                }
            ],
        }
    )
    graph["digest"] = {
        "content_type": "meeting",
        "title": "Report",
        "summary": [{"text": "The report ships Friday.", "span_ids": ["s1"], "basis": "confirmed", "start_ms": 1000}],
        "key_figures": [],
    }
    projected = project_meeting({"meeting_id": "m1", "status": "ready", "prompt_release": "r", **graph})
    assert projected["graph"]["digest"]["key_figures"] == []


def test_a_likely_figure_claim_is_not_listed_on_the_walkaway():
    graph = published_graph("m1")
    spoken = "i've only gotten three inputs out of ten"
    graph["spans"].append(
        {
            "span_id": "s2",
            "meeting_id": "m1",
            "kind": "speech",
            "start_ms": 5000,
            "end_ms": 8000,
            "raw_text": spoken,
            "text": spoken,
            "coarse": False,
            "overlap": False,
            "speaker_hypothesis_id": "h1",
        }
    )
    graph["claims"].append(
        {
            "claim_id": "c-likely",
            "kind": "figure",
            "status": "unresolved",
            "confidence": "likely",
            "text": "The example conflict-section message would report that three of ten inputs have been received.",
            "origin": "model",
            "citations": [
                {
                    "quote": spoken,
                    "span_id": "s2",
                    "relation": "entails",
                    "char_start": 0,
                    "char_end": len(spoken),
                    "start_ms": 5000,
                    "end_ms": 8000,
                }
            ],
        }
    )
    graph["digest"] = {
        "content_type": "meeting",
        "title": "Report",
        "summary": [{"text": "The report ships Friday.", "span_ids": ["s1"], "basis": "confirmed", "start_ms": 1000}],
        "key_figures": [],
    }
    projected = project_meeting({"meeting_id": "m1", "status": "ready", "prompt_release": "r", **graph})
    assert projected["graph"]["digest"]["key_figures"] == []


def test_confirmed_figures_are_named_in_the_summary_when_the_digest_omitted_them():
    graph = published_graph("m1")
    spoken = "or ten interviews and i've only got a nine back"
    graph["spans"].append(
        {
            "span_id": "s2",
            "meeting_id": "m1",
            "kind": "speech",
            "start_ms": 5000,
            "end_ms": 8000,
            "raw_text": spoken,
            "text": spoken,
            "coarse": False,
            "overlap": False,
            "speaker_hypothesis_id": "h1",
        }
    )
    graph["claims"].append(
        {
            "claim_id": "c-fig",
            "kind": "figure",
            "status": "supported",
            "text": "Nine responses came back from ten interviews.",
            "origin": "model",
            "citations": [
                {
                    "quote": spoken,
                    "span_id": "s2",
                    "relation": "entails",
                    "char_start": 0,
                    "char_end": len(spoken),
                    "start_ms": 5000,
                    "end_ms": 8000,
                }
            ],
        }
    )
    graph["digest"] = {
        "content_type": "meeting",
        "title": "Report",
        "summary": [{"text": "The report ships Friday.", "span_ids": ["s1"], "basis": "confirmed", "start_ms": 1000}],
        "key_figures": [],
    }
    projected = project_meeting({"meeting_id": "m1", "status": "ready", "prompt_release": "r", **graph})
    summary = projected["graph"]["digest"]["summary"]
    assert any("Nine responses came back from ten interviews." in (row.get("text") or "") for row in summary)
    named = next(row for row in summary if "Nine responses came back from ten interviews." in (row.get("text") or ""))
    assert named["span_ids"] == ["s2"]
    assert named["start_ms"] == 5000


def test_long_spans_become_several_two_line_cues_and_fall_back_to_raw_text():
    long_text = " ".join(["word"] * 60)  # 299 characters
    cues = webvtt(
        [
            {"span_id": "s1", "kind": "speech", "start_ms": 0, "end_ms": 30_000, "text": long_text},
            {"span_id": "s2", "kind": "speech", "start_ms": 31_000, "end_ms": 32_000, "text": "", "raw_text": "raw words <here>"},
        ]
    )
    blocks = [block.strip() for block in cues.split("\n\n") if "-->" in block]
    texts = [block.split("\n", 2)[2] for block in blocks]
    assert len(blocks) >= 4
    assert all(len(line) <= 42 for text in texts for line in text.split("\n"))
    assert all(len(text.split("\n")) <= 2 for text in texts)
    assert blocks[0].split("\n")[1].startswith("00:00:00.000 -->")
    assert "00:00:30.000" in blocks[-2].split("\n")[1]
    assert texts[-1] == "raw words &lt;here&gt;"


def test_brief_exports_carry_the_walkaway_when_a_meeting_has_one():
    graph = published_graph("m1")
    graph["digest"] = {
        "content_type": "meeting",
        "title": "Report shipping review",
        "summary": [{"text": "The team agreed to ship the report on Friday.", "span_ids": ["s1"], "basis": "confirmed", "start_ms": 1000}],
        "decisions": [{"statement": "Ship the report on Friday", "status": "agreed", "decided_by": "spk_1", "span_ids": ["s1"], "basis": "likely", "start_ms": 1000}],
        "actions": [{"task": "Send the report <draft>", "assignee": "h1", "due": "Friday", "agreed": True, "span_ids": ["s1"], "basis": "confirmed", "start_ms": 1000}],
    }
    projected = project_meeting({"meeting_id": "m1", "status": "ready", "prompt_release": "r", **graph})
    _, page = render_local("brief.html", projected)
    text = page.decode("utf-8")
    assert "<h1>Report shipping review</h1>" in text
    assert "Agreed: Ship the report on Friday (decided by Speaker 2) [likely] (0:01)" in text
    assert "Send the report &lt;draft&gt; (owner h1) (due Friday)" in text
    assert "<script" not in text.split("</h1>", 1)[1]
    mime, pdf = render_local("brief.pdf", projected)
    assert mime == "application/pdf" and pdf.startswith(b"%PDF")


def test_digest_passes_speakers_perspectives_and_outcome_only_when_cited():
    graph = published_graph("m1")
    graph["digest"] = {
        "content_type": "discussion",
        "title": "Hearing",
        "summary": [],
        "speakers": [
            {"id": "spk_0", "name": "Dr. Casserly", "role": "witness", "span_ids": ["s1"]},
            {"id": "spk_1", "name": "Ghost", "role": None, "span_ids": ["gone"]},
        ],
        "perspectives": [
            {"speaker": "spk_0", "position": "Keep the 2014 goal.", "span_ids": ["s1"], "start_ms": 1000},
            {"speaker": "spk_1", "position": "Invented.", "span_ids": ["gone"], "start_ms": 0},
        ],
        "outcome": {"text": "No decision was reached.", "span_ids": ["s1"], "start_ms": 1000},
    }
    digest = project_meeting({"meeting_id": "m1", "status": "ready", "prompt_release": "r", **graph})["graph"]["digest"]
    assert [row["name"] for row in digest["speakers"]] == ["Dr. Casserly"]
    assert [row["position"] for row in digest["perspectives"]] == ["Keep the 2014 goal."]
    assert digest["outcome"]["text"] == "No decision was reached."
    graph["digest"]["outcome"] = {"text": "Ghost.", "span_ids": ["gone"]}
    assert project_meeting({"meeting_id": "m1", "status": "ready", "prompt_release": "r", **graph})["graph"]["digest"]["outcome"] is None


def test_brief_uses_names_a_person_gave_voices_and_never_a_raw_voice_id():
    graph = published_graph("m1")
    graph["digest"] = {
        "content_type": "meeting", "title": "Plan",
        "summary": [{"text": "Speaker hypothesis spk_1 will send the quote.", "span_ids": ["s1"], "basis": "confirmed", "start_ms": 1000}],
        "decisions": [{"statement": "Ship Friday", "status": "agreed", "decided_by": "spk_1", "span_ids": ["s1"], "basis": "confirmed", "start_ms": 1000}],
        "speakers": [{"id": "spk_1", "name": "Priya", "role": "lead", "span_ids": ["s1"]}],
    }
    projected = project_meeting({"meeting_id": "m1", "status": "ready", "prompt_release": "r", **graph})
    mime, body = render_local("brief.html", projected)
    text = body.decode()
    assert "decided by Priya (lead)" in text and "Priya (lead) will send the quote." in text and "spk_" not in text
    assert "Speaker hypothesis" not in text
    voiced = [dict(projected["graph"]["spans"][0], speaker_hypothesis_id="spk_1", speaker_display="Priya Nair")]
    typed = dict(projected["graph"], spans=voiced + projected["graph"]["spans"][1:])
    mime, body = render_local("brief.html", {**projected, "graph": typed})
    assert "decided by Priya Nair" in body.decode()  # a typed name outranks the one the transcript gave


def test_digest_drops_a_reply_to_a_line_that_is_gone_and_keeps_topics_contiguous():
    graph = published_graph("m1")
    graph["spans"].append(dict(graph["spans"][0], span_id="s9", start_ms=15000, end_ms=20000))
    graph["digest"] = {
        "content_type": "meeting", "title": "x", "summary": [],
        "open_questions": [{"question": "Who?", "asked_span_id": "s1", "answered": True, "answer": "Me", "answer_span_id": "gone", "answer_ms": 5, "start_ms": 1000}],
        "chapters": [
            {"title": "A", "gist": "", "start_span_id": "s1", "start_ms": 0, "end_ms": 4000},
            {"title": "Gone", "gist": "", "start_span_id": "gone", "start_ms": 5000, "end_ms": 9000},
            {"title": "C", "gist": "", "start_span_id": "s1", "start_ms": 10000, "end_ms": 99999},
        ],
    }
    digest = project_meeting({"meeting_id": "m1", "status": "ready", "prompt_release": "r", **graph})["graph"]["digest"]
    question = digest["open_questions"][0]
    assert (question["answered"], question["answer"], question["answer_span_id"]) == (False, None, None)
    assert [(c["title"], c["start_ms"], c["end_ms"]) for c in digest["chapters"]] == [("A", 0, 10000), ("C", 10000, 20000)]  # contiguous, and the last stops at the last spoken line


def test_summary_names_the_task_that_uploaded_the_recording_so_a_client_can_tie_its_own_submission_to_it():
    uploaded = project_meeting({"meeting_id": "m1", "status": "queued", "object_key": "uploads/AbC-123_x/Weekly sync.mp4"})
    assert summary(uploaded)["task_id"] == "AbC-123_x"
    assert "task_id" not in summary(project_meeting({"meeting_id": "m2", "status": "queued", "object_key": "derivatives/local.mp4"}))
    assert "task_id" not in summary(project_meeting({"meeting_id": "m3", "status": "queued", "object_key": "uploads/../x/y.mp4"}))


def test_a_script_in_the_summary_text_is_escaped_in_the_brief_even_when_a_diagram_is_present():
    graph = published_graph("m1")
    graph["digest"] = {
        "content_type": "meeting", "title": "T",
        "summary": [{"text": "Ship <script>alert(1)</script> now.", "span_ids": ["s1"], "basis": "confirmed", "start_ms": 1000}],
        "diagram": {"kind": "flowchart", "title": "Flow", "mermaid": "flowchart LR\n  A --> B", "span_ids": ["s1"], "start_ms": 1000},
    }
    projected = project_meeting({"meeting_id": "m1", "status": "ready", "prompt_release": "r", **graph})
    _, page = render_local("brief.html", projected)
    text = page.decode("utf-8")
    body = text.split("</h1>", 1)[1]
    assert "<script>alert" not in body and "&lt;script&gt;alert(1)&lt;/script&gt;" in body
    # A diagram the server can draw is inline SVG: the page needs no script at all, and none comes from the text.
    assert "<script" not in body and "<svg" in body and ">A</text>" in body


def test_the_context_block_never_carries_storage_keys_or_batch_ids():
    raw = {"meeting_id": "m1", "status": "queued", "object_key": "uploads/t/x.mp4", "context": {
        "purpose": "Why we meet", "batch_id": "b1",
        "items": [{"name": "a.md", "key": "context/b1/00-a.md", "bytes": 10, "status": "ready", "reason": None, "chars": 10, "summary": "gist"},
                  {"name": "b.pdf", "key": "context/b1/01-b.pdf", "status": "weird", "reason": "r", "chars": True}]}}
    block = summary(project_meeting(raw))["context"]
    assert block == {"purpose": "Why we meet", "items": [
        {"name": "a.md", "status": "ready", "reason": None, "chars": 10, "summary": "gist"},
        {"name": "b.pdf", "status": "pending", "reason": "r", "chars": None, "summary": None},  # an unknown status is pending; a boolean is not a size
    ]}
    assert "context/b1" not in str(summary(project_meeting(raw))) and "b1" not in str(block)


def test_a_digest_statement_loses_commentary_about_the_transcript_itself():
    from quotient.graph.gate import _digest

    spans = {"s1": {"kind": "speech", "start_ms": 0, "end_ms": 4000}}
    stored = {
        "content_type": "discussion",
        "title": "Hearing",
        "perspectives": [
            {"speaker": "spk_2", "text": "Challenges the distinction between national and federal standards; the continuing argument under Speaker 8 criticizes dependence on Washington.", "span_ids": ["s1"], "start_ms": 0},
            {"speaker": "spk_3", "text": "States that retaining the 2014 requirements is critical; the year is completed in the following line labeled Speaker 7.", "span_ids": ["s1"], "start_ms": 0},
            {"speaker": "spk_4", "text": "The continuing argument under spk_2 supports the plan.", "span_ids": ["s1"], "start_ms": 0},
            {"speaker": "spk_1", "text": "Speaker 1 stressed the need for data systems and proposed three years.", "span_ids": ["s1"], "start_ms": 0},
        ],
    }
    out = _digest(stored, spans)["perspectives"]
    assert [row["text"] for row in out] == [
        "Challenges the distinction between national and federal standards.",
        "States that retaining the 2014 requirements is critical.",
        "Speaker 1 stressed the need for data systems and proposed three years.",  # naming a speaker is fine; describing lines is not
    ]
    assert "continuing argument" in stored["perspectives"][0]["text"]  # the stored digest itself is not changed


def test_a_choice_described_from_the_past_is_not_a_decision():
    from quotient.graph.gate import _digest

    spans = {"s1": {"kind": "speech", "start_ms": 0, "end_ms": 4000}}
    stored = {"decisions": [
        {"statement": "Historically, Creative Commons chose to offer a suite of licenses.", "status": "agreed", "span_ids": ["s1"], "start_ms": 0},
        {"statement": "The team chose to ship the export on Friday.", "status": "agreed", "span_ids": ["s1"], "start_ms": 0},
        {"statement": "Previously we agreed, and now we will revisit it in March.", "status": "tentative", "span_ids": ["s1"], "start_ms": 0},
    ]}
    assert [row["statement"] for row in _digest(stored, spans)["decisions"]] == [
        "The team chose to ship the export on Friday.",
        "Previously we agreed, and now we will revisit it in March.",  # "previously" can introduce a real, current decision, so it is kept
    ]


def test_a_stored_action_owner_who_never_spoke_the_cited_line_is_corrected_or_cleared():
    from quotient.graph.gate import _digest

    spans = {
        "p1": {"kind": "speech", "start_ms": 0, "end_ms": 3000, "speaker_hypothesis_id": "spk_1", "text": "um we will be explicit about every requirement"},
        "p2": {"kind": "speech", "start_ms": 4000, "end_ms": 6000, "speaker_hypothesis_id": "spk_0", "text": "Maddy can you send the notes"},
        "p3": {"kind": "speech", "start_ms": 6500, "end_ms": 7500, "speaker_hypothesis_id": "spk_2", "text": "I'll send them"},
        "p4": {"kind": "speech", "start_ms": 8000, "end_ms": 10000, "speaker_hypothesis_id": "spk_1", "text": "The deadline is Friday."},
        "p5": {"kind": "speech", "start_ms": 11000, "end_ms": 13000, "speaker_hypothesis_id": "spk_0", "text": "can you book Tuesday"},
        "p6": {"kind": "speech", "start_ms": 13500, "end_ms": 15500, "speaker_hypothesis_id": "spk_1", "text": "all right let's book it"},
        "p7": {"kind": "speech", "start_ms": 16000, "end_ms": 18000, "speaker_hypothesis_id": "spk_1", "text": "give me the link and login so i can use"},
        "p8": {"kind": "speech", "start_ms": 18500, "end_ms": 19500, "speaker_hypothesis_id": "spk_0", "text": "yeah sure"},
    }
    stored = {"actions": [
        {"task": "Classify", "assignee": "spk_2", "span_ids": ["p1"], "start_ms": 0},
        {"task": "Send the notes", "assignee": "spk_2", "span_ids": ["p2", "p3"], "start_ms": 4000},
        {"task": "Send again", "assignee": "spk_2", "span_ids": ["p2"], "start_ms": 4000},
        {"task": "Send Friday", "assignee": "spk_1", "span_ids": ["p2", "p4"], "start_ms": 4000},
        {"task": "Book Tuesday", "assignee": "spk_0", "span_ids": ["p5", "p6"], "start_ms": 11000},
        {"task": "Provide the link", "assignee": "spk_2", "span_ids": ["p7", "p8"], "start_ms": 16000},
    ]}
    assert [(a["task"], a["assignee"]) for a in _digest(stored, spans)["actions"]] == [
        ("Classify", "spk_1"),
        ("Send the notes", "spk_2"),
        ("Send again", None),
        ("Send Friday", None),
        ("Book Tuesday", None),
        ("Provide the link", None),
    ]
    assert stored["actions"][0]["assignee"] == "spk_2"  # the stored digest itself is not changed


def test_a_stored_decision_keeps_decided_by_only_when_one_voice_spoke_the_cited_lines():
    from quotient.graph.gate import _digest

    spans = {
        "d1": {"kind": "speech", "start_ms": 0, "end_ms": 2000, "speaker_hypothesis_id": "spk_0", "text": "Should we ship Friday?"},
        "d2": {"kind": "speech", "start_ms": 2000, "end_ms": 4000, "speaker_hypothesis_id": "spk_1", "text": "The weather is fine."},
        "d3": {"kind": "speech", "start_ms": 4000, "end_ms": 6000, "speaker_hypothesis_id": "spk_1", "text": "We will ship Friday."},
    }
    stored = {"decisions": [
        {"statement": "Ship Friday.", "status": "agreed", "decided_by": "spk_1", "span_ids": ["d1", "d2"], "start_ms": 0},
        {"statement": "Ship Friday as one voice.", "status": "agreed", "decided_by": "spk_1", "span_ids": ["d3"], "start_ms": 4000},
    ]}
    assert [(d["statement"], d["decided_by"]) for d in _digest(stored, spans)["decisions"]] == [
        ("Ship Friday.", None),
        ("Ship Friday as one voice.", "spk_1"),
    ]


def test_positional_wording_is_removed_only_when_it_is_about_the_transcript_and_a_refusal_is_not_a_promise():
    from quotient.graph.gate import _PROMISE, _unleak

    # Ordinary English in a lecture about code, charts or a protocol stays.
    for kept in (
        "Revenue is shown on the line labelled Q3 in the chart, which rose 12%.",
        "Lee proposes a retry in the following turn of the protocol handshake.",
        "The panel discusses the continuing argument over funding.",
        "The lecturer walks through the code; in the next line of the loop the counter increments.",
    ):
        assert _unleak(kept) == kept
    # Commentary about the transcript's own layout goes, with the rest of the sentence kept.
    assert _unleak("In the following line, Speaker 7 completes the thought; the team agrees to ship Friday.") == "the team agrees to ship Friday."
    assert _unleak("The continuing argument under Speaker 8 is that costs rise.") == ""
    # A promise binds an owner; a refusal does not.
    for promise in ("I'll send it", "We’ll send it", "I can send it", "I will.", "I'm gonna send it", "We're going to ship it"):
        assert _PROMISE.search(promise), promise
    for refusal in ("I can't make Friday", "I can’t", "We will not do that", "We’ll never"):
        assert not _PROMISE.search(refusal), refusal


def test_a_damaged_stored_digest_loses_the_damaged_rows_and_never_the_meeting():
    from quotient.graph.gate import _digest

    spans = {"s1": {"kind": "speech", "start_ms": 0, "end_ms": 4000, "speaker_hypothesis_id": "spk_1", "text": "I will send it."}}
    stored = {
        "content_type": "meeting", "title": "T",
        "summary": [{"text": "Damaged citations.", "span_ids": True}, {"text": "Fine.", "span_ids": ["s1"]}, {"text": "Float.", "span_ids": 1.5}],
        "actions": [
            {"task": "Unhashable owner", "assignee": {"a": 1}, "span_ids": ["s1"]},
            {"task": "List owner", "assignee": ["spk_1"], "span_ids": ["s1"]},
            {"task": "Fine", "assignee": "spk_1", "span_ids": ["s1"]},
        ],
        "open_questions": [{"question": "Q?", "asked_span_id": "s1", "answered": True, "answer": "A", "answer_span_id": ["s1"]}],
        "disagreements": [{"topic": "t", "positions": "not a list", "span_ids": ["s1"]}, {"topic": "u", "positions": 3, "span_ids": ["s1"]}],
        "decisions": 7, "chapters": "x",
    }
    out = _digest(stored, spans)
    assert [row["text"] for row in out["summary"]] == ["Fine."]
    assert [(row["task"], row["assignee"]) for row in out["actions"]] == [("Unhashable owner", "spk_1"), ("List owner", "spk_1"), ("Fine", "spk_1")]
    assert out["open_questions"][0]["answered"] is False and out["open_questions"][0]["answer_span_id"] is None
    assert out["decisions"] == [] and out["chapters"] == []


def test_span_id_in_running_prose_stays_and_named_speakers_count_as_commentary():
    from quotient.graph.gate import _digest, _unleak

    assert _unleak("Propagate the trace ID and span ID across services.") == "Propagate the trace ID and span ID across services."
    assert _unleak("Each span id must be unique in the HTML.") == "Each span id must be unique in the HTML."
    assert _unleak("The list is span ids: s1, s2.") == ""  # an id list written out is the transcript's layout
    assert _unleak("The writer cites span_ids for each row.") == ""
    # Sentences are judged one at a time: a sentence that is only positional wording stays when no speaker is in it.
    assert _unleak("Speaker 1 opens. In the next line of the loop, the counter increments.") == "Speaker 1 opens. In the next line of the loop, the counter increments."
    assert _unleak("Costs rise. In the following line, Speaker 7 completes the thought.") == "Costs rise."
    spans = {"s1": {"kind": "speech", "start_ms": 0, "end_ms": 4000}}
    stored = {"speakers": [{"id": "spk_1", "name": "Priya", "span_ids": ["s1"]}], "perspectives": [
        {"speaker": "spk_1", "text": "Costs will rise. In the following line, Priya completes the thought.", "span_ids": ["s1"], "start_ms": 0},
        {"speaker": "spk_1", "text": "In the next line of the loop the counter increments.", "span_ids": ["s1"], "start_ms": 0},
    ]}
    assert [row["text"] for row in _digest(stored, spans)["perspectives"]] == ["Costs will rise.", "In the next line of the loop the counter increments."]


def test_read_time_cleaning_keeps_what_is_left_and_never_leaves_an_empty_answer_or_one_sided_dispute():
    from quotient.graph.gate import _digest

    spans = {s: {"kind": "speech", "start_ms": i * 5000, "end_ms": i * 5000 + 4000} for i, s in enumerate(("s1", "s2", "s3"))}
    stored = {
        "speakers": [],
        "chapters": [
            {"title": "Pricing", "gist": "The continuing argument under Speaker 8 is about cost.", "start_span_id": "s1", "start_ms": 0, "end_ms": 15000},
            {"title": "Owners", "gist": "Who owns it.", "start_span_id": "s2", "start_ms": 5000, "end_ms": 30000},
        ],
        "open_questions": [{"question": "Who owns it?", "asked_span_id": "s1", "answered": True, "answer": "Completed in the following line labelled Speaker 7.", "answer_span_id": "s2", "answer_ms": 5000}],
        "disagreements": [
            {"topic": "t", "positions": [{"speaker": "spk_0", "position": "wait", "span_ids": ["s1"]}, {"speaker": "spk_1", "position": "The continuing argument under Speaker 8 repeats.", "span_ids": ["s2"]}], "span_ids": ["s1"]},
            {"topic": "u", "positions": [{"speaker": "spk_0", "position": "go", "span_ids": ["s1"]}, {"speaker": "spk_1", "position": "no", "span_ids": ["s2"]}], "span_ids": ["s1"]},
        ],
        "risks": [{"risk": "Per span_ids s4 the vendor may slip", "span_ids": ["s1"]}, {"risk": "The vendor may slip.", "span_ids": ["s1"]}],
        "concepts": [{"term": "Pivot span_ids: [s1]", "explanation": "x", "span_ids": ["s1"]}],
    }
    out = _digest(stored, spans)
    # A topic whose gist is only commentary keeps its title and the timeline stays whole; an overlap is clipped to the next start, and the last topic stops at the last spoken line.
    assert [(c["title"], c["gist"], c["start_ms"], c["end_ms"]) for c in out["chapters"]] == [("Pricing", "", 0, 5000), ("Owners", "Who owns it.", 5000, 14000)]
    question = out["open_questions"][0]
    assert (question["answered"], question["answer"], question["answer_span_id"]) == (False, None, None)
    assert [d["topic"] for d in out["disagreements"]] == ["u"]  # one side left is not a disagreement
    assert [r["risk"] for r in out["risks"]] == ["The vendor may slip."] and out["concepts"] == []


def test_a_stored_digest_diagram_of_any_other_type_is_not_shown():
    from quotient.graph.gate import _digest

    spans = {"s1": {"kind": "speech", "start_ms": 0, "end_ms": 4000}}
    for source, shown in (("flowchart TD\n A --> B", True), ("sequenceDiagram\n A->>B: hi", True), ("xychart-beta\n bar [1]", False), ("gantt\n x", False), ("", False), ("   ", False)):
        out = _digest({"diagram": {"kind": "flowchart", "mermaid": source, "span_ids": ["s1"]}}, spans)
        assert (out["diagram"] is not None) is shown, source


def test_downloads_name_one_person_split_across_two_voices_once():
    from quotient.export.project import _named

    names = {"spk_0": "Jason Pham", "spk_1": "Maddy", "spk_2": "Maddy"}
    assert _named("spk_0 shows the lookup to spk_1 and spk_2.", names) == "Jason Pham shows the lookup to Maddy."
    assert _named("Maddy and Maddy's mentor met.", names) == "Maddy and Maddy's mentor met."
