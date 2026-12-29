"""Integration key and /v1 job contract."""

from __future__ import annotations

import time

from starlette.testclient import TestClient

from conftest import base_headers
from quotient.app import create_app
from quotient.auth.context import RejectingVerifier
from quotient.public.jobs import JobBoard
from quotient.public.keys import MemoryDirectory
from quotient.worker.memory import MemoryPort
from quotient.worker.port import PortError


def _stack(port: MemoryPort | None = None, *, poll: float = 0.05, environ: dict | None = None):
    port = port or MemoryPort()
    directory = MemoryDirectory()
    board = JobBoard(port, poll_seconds=poll)
    app = create_app(
        auth_bypass=False,
        verifier=RejectingVerifier(),
        port=port,
        directory=directory,
        board=board,
        environ=environ or {},
    )
    return app, port, directory, board


def _token(client: TestClient) -> str:
    response = client.post("/v1/keys")
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["scope"] == "local"
    assert body["key"]["revoked_at"] is None
    assert "expires" not in body["key"]
    return body["key"]["token"]


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _recording(**outputs) -> dict:
    body = {
        "media": {"object_key": "derivatives/demo-call.mp4"},
        "outputs": outputs or {"transcript": True},
        "stream": False,
    }
    return body


def _finish(port: MemoryPort, meeting_id: str) -> None:
    port.settle(
        meeting_id,
        status="ready",
        prompt_release="meeting.digest.v1",
        graph={
            "spans": [
                {
                    "span_id": "s1",
                    "kind": "speech",
                    "raw_text": "We will ship on Friday.",
                    "text": "We will ship on Friday.",
                    "start_ms": 0,
                    "end_ms": 1200,
                }
            ],
            "observations": [{"statement": "A slide says Friday.", "start_ms": 100, "end_ms": 400}],
            "claims": [
                {
                    "claim_id": "c1",
                    "kind": "commitment",
                    "status": "supported",
                    "text": "Ship on Friday",
                    "origin": "model",
                    "citations": [
                        {
                            "span_id": "s1",
                            "quote": "We will ship on Friday.",
                            "start_ms": 0,
                            "end_ms": 1200,
                            "relation": "entails",
                        }
                    ],
                }
            ],
            "findings": [
                {
                    "finding_id": "f1",
                    "dimension": "commitment",
                    "stance": "supports",
                    "text": "The group will ship on Friday.",
                    "claim_ids": ["c1"],
                }
            ],
            "digest": {
                "title": "Friday ship",
                "content_type": "meeting",
                "summary": [{"text": "The group will ship on Friday.", "span_ids": ["s1"]}],
                "decisions": [{"statement": "Ship on Friday.", "span_ids": ["s1"]}],
                "actions": [{"task": "Ship the build.", "span_ids": ["s1"]}],
                "open_questions": [{"question": "Who ships?", "span_ids": ["s1"], "answered": False}],
            },
        },
    )


class _UploadPort(MemoryPort):
    def __init__(self) -> None:
        super().__init__()
        self.uploads = 0

    def upload_target(self, task_id, filename, media_type, byte_size):
        del task_id, filename, media_type, byte_size
        self.uploads += 1
        raise PortError("invalid", "Only audio or video recordings can be uploaded.")


def test_a_key_never_expires_and_a_revoked_key_is_rejected():
    app, _port, _directory, _board = _stack()
    with TestClient(app) as remote, TestClient(app, client=("127.0.0.1", 9)) as local:
        assert remote.post("/v1/keys").status_code == 403
        token = _token(local)
        again = local.get("/v1/keys")
        assert again.status_code == 200
        assert again.json()["key"]["token"] == token
        created = remote.post("/v1/jobs", headers=_auth(token), json=_recording())
        assert created.status_code == 202
        assert local.post("/v1/keys").status_code == 409
        revoked = local.post("/v1/keys/revoke")
        assert revoked.status_code == 200
        assert "token" not in revoked.json()["key"]
        assert revoked.json()["key"]["revoked_at"]
        assert remote.post("/v1/jobs", headers=_auth(token), json=_recording()).status_code == 401
        replacement = _token(local)
        assert replacement != token
        assert remote.post("/v1/jobs", headers=_auth(replacement), json=_recording()).status_code == 202


def test_another_key_cannot_read_the_job():
    app, _port, _directory, _board = _stack()
    with TestClient(app, client=("127.0.0.1", 9)) as local, TestClient(app) as remote:
        first = _token(local)
        created = remote.post("/v1/jobs", headers=_auth(first), json=_recording())
        job_id = created.json()["job_id"]
        assert local.post("/v1/keys/revoke").status_code == 200
        second = _token(local)
        assert remote.get(f"/v1/jobs/{job_id}", headers=_auth(second)).status_code == 404
        assert remote.get(f"/v1/jobs/{job_id}", headers=_auth(first)).status_code == 401


def test_a_bad_output_spec_is_rejected_before_an_upload_target():
    port = _UploadPort()
    app, _port, _directory, _board = _stack(port)
    with TestClient(app, client=("127.0.0.1", 9)) as local, TestClient(app) as remote:
        token = _token(local)
        response = remote.post(
            "/v1/jobs",
            headers=_auth(token),
            json={
                "media": {"filename": "call.mp4", "media_type": "video/mp4", "byte_size": 10},
                "outputs": {},
                "stream": False,
            },
        )
        assert response.status_code == 400
        assert port.uploads == 0


def test_context_may_be_omitted_and_sections_follow_the_spec():
    app, port, _directory, _board = _stack()
    with TestClient(app, client=("127.0.0.1", 9)) as local, TestClient(app) as remote:
        token = _token(local)
        created = remote.post(
            "/v1/jobs",
            headers=_auth(token),
            json={
                "media": {"object_key": "derivatives/demo-call.mp4"},
                "outputs": {"transcript": True, "analysis": {"summary": True, "findings": True}},
                "stream": False,
            },
        )
        assert created.status_code == 202
        assert "context_uploads" not in created.json()
        job_id = created.json()["job_id"]
        started = remote.post(f"/v1/jobs/{job_id}/submit", headers=_auth(token), json={"upload_complete": True})
        assert started.status_code == 200
        meeting_id = started.json()["meeting_id"]
        _finish(port, meeting_id)
        transcript = remote.get(f"/v1/jobs/{job_id}/transcript", headers=_auth(token))
        assert transcript.status_code == 200
        assert transcript.json()["transcript"]["audio"] == "We will ship on Friday."
        assert transcript.json()["transcript"]["video"] == "A slide says Friday."
        assert "analysis" not in transcript.json()
        analysis = remote.get(f"/v1/jobs/{job_id}/analysis", headers=_auth(token))
        assert analysis.status_code == 200
        body = analysis.json()["analysis"]
        assert body["summary"][0]["text"] == "The group will ship on Friday."
        assert body["findings"][0]["finding_id"] == "f1"
        assert "decisions" not in body
        assert "actions" not in body
        both = remote.post(
            "/v1/jobs",
            headers=_auth(token),
            json={
                "media": {"object_key": "derivatives/demo-other.mp4"},
                "outputs": {"transcript": True, "analysis": True},
                "stream": False,
            },
        )
        other = both.json()["job_id"]
        submitted = remote.post(f"/v1/jobs/{other}/submit", headers=_auth(token), json={"upload_complete": True})
        _finish(port, submitted.json()["meeting_id"])
        full = remote.get(f"/v1/jobs/{other}/analysis", headers=_auth(token)).json()["analysis"]
        assert full["decisions"][0]["statement"] == "Ship on Friday."
        assert full["actions"][0]["task"] == "Ship the build."
        assert full["questions"][0]["question"] == "Who ships?"


def test_public_analysis_findings_name_the_settled_person():
    app, port, _directory, _board = _stack()
    with TestClient(app, client=("127.0.0.1", 9)) as local, TestClient(app) as remote:
        token = _token(local)
        created = remote.post(
            "/v1/jobs",
            headers=_auth(token),
            json=_recording(analysis={"findings": True}),
        )
        job_id = created.json()["job_id"]
        started = remote.post(f"/v1/jobs/{job_id}/submit", headers=_auth(token), json={"upload_complete": True})
        meeting_id = started.json()["meeting_id"]
        port.settle(
            meeting_id,
            status="ready",
            prompt_release="meeting.digest.v1",
            graph={
                "spans": [
                    {
                        "span_id": "s1",
                        "kind": "speech",
                        "raw_text": "We will ship on Friday.",
                        "text": "We will ship on Friday.",
                        "start_ms": 0,
                        "end_ms": 1200,
                        "speaker_hypothesis_id": "spk_8",
                        "speaker_display": "Bill Kollatos",
                    }
                ],
                "claims": [
                    {
                        "claim_id": "c1",
                        "kind": "commitment",
                        "status": "supported",
                        "text": "Ship on Friday",
                        "origin": "model",
                        "citations": [
                            {
                                "span_id": "s1",
                                "quote": "We will ship on Friday.",
                                "start_ms": 0,
                                "end_ms": 1200,
                                "relation": "entails",
                            }
                        ],
                    }
                ],
                "findings": [
                    {
                        "finding_id": "f1",
                        "dimension": "commitment",
                        "stance": "supports",
                        "text": "Spk_8 says they will send the item out.",
                        "claim_ids": ["c1"],
                    },
                    {
                        "finding_id": "f2",
                        "dimension": "commitment",
                        "stance": "supports",
                        "text": "spk_1 will send the quote.",
                        "claim_ids": ["c1"],
                    },
                ],
            },
        )
        analysis = remote.get(f"/v1/jobs/{job_id}/analysis", headers=_auth(token))
        assert analysis.status_code == 200
        texts = [row["text"] for row in analysis.json()["analysis"]["findings"]]
        assert "Bill Kollatos says they will send the item out." in texts
        assert "Speaker 2 will send the quote." in texts
        assert all("spk_" not in text.lower() for text in texts)


def test_cached_public_analysis_does_not_keep_a_voice_id_after_the_meeting_is_gone():
    app, port, _directory, board = _stack()
    with TestClient(app, client=("127.0.0.1", 9)) as local, TestClient(app) as remote:
        token = _token(local)
        created = remote.post(
            "/v1/jobs",
            headers=_auth(token),
            json=_recording(analysis={"findings": True}),
        )
        job_id = created.json()["job_id"]
        started = remote.post(f"/v1/jobs/{job_id}/submit", headers=_auth(token), json={"upload_complete": True})
        meeting_id = started.json()["meeting_id"]
        _finish(port, meeting_id)
        primed = remote.get(f"/v1/jobs/{job_id}/analysis", headers=_auth(token))
        assert primed.status_code == 200
        job = board._jobs[job_id]
        job["result"]["analysis"]["findings"][0]["text"] = "Spk_0 says improving the lookup is next."
        port._rows.pop(meeting_id)
        analysis = remote.get(f"/v1/jobs/{job_id}/analysis", headers=_auth(token))
        assert analysis.status_code == 200
        text = analysis.json()["analysis"]["findings"][0]["text"]
        assert text == "Speaker 1 says improving the lookup is next."
        assert "spk_" not in text.lower()


def test_public_analysis_names_the_settled_person_on_owner_fields():
    app, port, _directory, _board = _stack()
    with TestClient(app, client=("127.0.0.1", 9)) as local, TestClient(app) as remote:
        token = _token(local)
        created = remote.post(
            "/v1/jobs",
            headers=_auth(token),
            json=_recording(analysis={"decisions": True, "actions": True, "questions": True}),
        )
        job_id = created.json()["job_id"]
        started = remote.post(f"/v1/jobs/{job_id}/submit", headers=_auth(token), json={"upload_complete": True})
        meeting_id = started.json()["meeting_id"]
        port.settle(
            meeting_id,
            status="ready",
            prompt_release="meeting.digest.v1",
            graph={
                "spans": [
                    {
                        "span_id": "s1",
                        "kind": "speech",
                        "raw_text": "I will send the item out.",
                        "text": "I will send the item out.",
                        "start_ms": 0,
                        "end_ms": 1200,
                        "speaker_hypothesis_id": "spk_8",
                        "speaker_display": "Bill Kollatos",
                    },
                    {
                        "span_id": "s2",
                        "kind": "speech",
                        "raw_text": "Who sends the quote?",
                        "text": "Who sends the quote?",
                        "start_ms": 1300,
                        "end_ms": 2000,
                        "speaker_hypothesis_id": "spk_1",
                    },
                ],
                "digest": {
                    "title": "Send the item",
                    "content_type": "meeting",
                    "decisions": [{"statement": "Send the item out.", "span_ids": ["s1"], "decided_by": "spk_8"}],
                    "actions": [
                        {"task": "Send the item out.", "span_ids": ["s1"], "assignee": "spk_8"},
                        {"task": "Send the quote.", "span_ids": ["s2"], "assignee": "spk_1"},
                    ],
                    "open_questions": [
                        {"question": "Who sends the quote?", "span_ids": ["s2"], "asked_by": "spk_1", "answered": False}
                    ],
                },
            },
        )
        analysis = remote.get(f"/v1/jobs/{job_id}/analysis", headers=_auth(token))
        assert analysis.status_code == 200
        body = analysis.json()["analysis"]
        assert body["decisions"][0]["decided_by"] == "Bill Kollatos"
        assert body["actions"][0]["assignee"] == "Bill Kollatos"
        assert body["actions"][1]["assignee"] == "Speaker 2"
        assert body["questions"][0]["asked_by"] == "Speaker 2"
        blob = str(body).lower()
        assert "spk_" not in blob


def test_transcript_only_hides_analysis():
    app, port, _directory, _board = _stack()
    with TestClient(app, client=("127.0.0.1", 9)) as local, TestClient(app) as remote:
        token = _token(local)
        created = remote.post("/v1/jobs", headers=_auth(token), json=_recording(transcript=True))
        job_id = created.json()["job_id"]
        started = remote.post(f"/v1/jobs/{job_id}/submit", headers=_auth(token), json={"upload_complete": True})
        _finish(port, started.json()["meeting_id"])
        assert remote.get(f"/v1/jobs/{job_id}/analysis", headers=_auth(token)).status_code == 404
        body = remote.get(f"/v1/jobs/{job_id}/transcript", headers=_auth(token)).json()
        assert "analysis" not in body
        assert "Friday" in body["transcript"]["audio"]


def test_stream_false_has_no_event_route_and_stream_true_emits_progress_then_result():
    app, port, _directory, _board = _stack()
    with TestClient(app, client=("127.0.0.1", 9)) as local, TestClient(app) as remote:
        token = _token(local)
        quiet = remote.post("/v1/jobs", headers=_auth(token), json=_recording())
        assert remote.get(f"/v1/jobs/{quiet.json()['job_id']}/events", headers=_auth(token)).status_code == 404
        created = remote.post(
            "/v1/jobs",
            headers=_auth(token),
            json={
                "media": {"object_key": "derivatives/demo-live.mp4"},
                "outputs": {"transcript": True},
                "stream": True,
            },
        )
        job_id = created.json()["job_id"]
        assert created.json()["events_url"] == f"/v1/jobs/{job_id}/events"
        started = remote.post(f"/v1/jobs/{job_id}/submit", headers=_auth(token), json={"upload_complete": True})
        meeting_id = started.json()["meeting_id"]

        def settle() -> None:
            time.sleep(0.15)
            _finish(port, meeting_id)

        import threading

        threading.Thread(target=settle, daemon=True).start()
        with remote.stream("GET", f"/v1/jobs/{job_id}/events", headers=_auth(token)) as response:
            assert response.status_code == 200
            text = response.read().decode()
        assert "event: progress" in text
        assert "event: result" in text
        assert "We will ship on Friday." in text


def test_a_portal_token_reads_keys_from_a_remote_peer_and_a_wrong_token_does_not():
    app, _port, _directory, _board = _stack(environ={"QUOTIENT_PORTAL_TOKEN": "portal-secret"})
    with TestClient(app) as remote:
        assert remote.get("/v1/keys").status_code == 403
        assert remote.get("/v1/keys", headers={"X-Quotient-Portal": "nope"}).status_code == 403
        opened = remote.get("/v1/keys", headers={"X-Quotient-Portal": "portal-secret"})
        assert opened.status_code == 200, opened.text
        issued = remote.post("/v1/keys", headers={"X-Quotient-Portal": "portal-secret"})
        assert issued.status_code == 201, issued.text


def test_mcp_rejects_the_integration_key_and_health_stays_open():
    app, _port, _directory, _board = _stack()
    with TestClient(app, client=("127.0.0.1", 9)) as local, TestClient(app) as remote:
        token = _token(local)
        assert remote.get("/health").status_code == 200
        response = remote.post(
            "/mcp",
            headers=base_headers(token),
            json={"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
        )
        assert response.status_code == 401


def test_a_missing_meeting_fails_the_job_on_startup():
    port = MemoryPort()
    board = JobBoard(port)
    board._jobs["abc123"] = {
        "job_id": "abc123",
        "key_id": "k",
        "subject": "key:k",
        "status": "working",
        "meeting_id": "missing",
        "stream": False,
        "outputs": {"transcript": True, "analysis": []},
        "progress_message": "",
        "failure_message": None,
        "updated_at": "2020-01-01T00:00:00Z",
    }
    app = create_app(
        auth_bypass=False,
        verifier=RejectingVerifier(),
        port=port,
        directory=MemoryDirectory(),
        board=board,
        environ={},
    )
    with TestClient(app):
        pass
    assert board._jobs["abc123"]["status"] == "failed"
    assert "no longer on this server" in board._jobs["abc123"]["failure_message"]


def test_a_job_cannot_name_another_persons_upload_or_playback_copy():
    app, _port, _directory, _board = _stack()
    with TestClient(app, client=("127.0.0.1", 9)) as local, TestClient(app) as remote:
        token = _token(local)
        stolen = remote.post(
            "/v1/jobs",
            headers=_auth(token),
            json={"media": {"object_key": "uploads/demo/call.mp4"}, "outputs": {"transcript": True}, "stream": False},
        )
        assert stolen.status_code == 400
        playback = remote.post(
            "/v1/jobs",
            headers=_auth(token),
            json={"media": {"object_key": "derivatives/AbCdEf-0.mp4"}, "outputs": {"transcript": True}, "stream": False},
        )
        assert playback.status_code == 400


def test_local_media_route_streams_the_disk_recording(tmp_path, monkeypatch):
    video = tmp_path / "clip.mp4"
    video.write_bytes(b"local-video")

    class DiskPort(MemoryPort):
        def local_media_path(self, meeting_id: str):
            return video if meeting_id == "m1" else None

    monkeypatch.setenv("QUOTIENT_ENVIRONMENT", "local")
    app, _port, _directory, _board = _stack(DiskPort(), environ={"QUOTIENT_ENVIRONMENT": "local"})
    with TestClient(app, client=("127.0.0.1", 9)) as local, TestClient(app, client=("8.8.8.8", 9)) as remote:
        played = local.get("/local/media/m1")
        assert played.status_code == 200
        assert played.content == b"local-video"
        assert remote.get("/local/media/m1").status_code == 404
        assert local.get("/local/media/missing").status_code == 404


def test_local_upload_route_stores_the_file_on_disk(tmp_path, monkeypatch):
    stored = {}

    class DiskPort(MemoryPort):
        def open_local_upload(self, task_id: str, filename: str):
            path = tmp_path / filename
            stored["path"] = path
            stored["key"] = f"uploads/{task_id}/{filename}"
            return path

    monkeypatch.setenv("QUOTIENT_ENVIRONMENT", "local")
    app, _port, _directory, _board = _stack(DiskPort(), environ={"QUOTIENT_ENVIRONMENT": "local"})
    with TestClient(app, client=("127.0.0.1", 9)) as local, TestClient(app, client=("8.8.8.8", 9)) as remote:
        put = local.put("/local/upload/task1/call.m4a", content=b"audio-bytes", headers={"Content-Type": "audio/mp4", "Origin": "http://127.0.0.1:3000"})
        assert put.status_code == 200
        assert stored["path"].read_bytes() == b"audio-bytes"
        preflight = local.options("/local/upload/task1/call.m4a", headers={"Origin": "http://127.0.0.1:3000", "Access-Control-Request-Method": "PUT"})
        assert preflight.status_code == 204
        assert preflight.headers.get("access-control-allow-origin") == "http://127.0.0.1:3000"
        assert remote.put("/local/upload/task1/call.m4a", content=b"nope").status_code == 404


def test_local_context_route_stores_the_reference_file(tmp_path, monkeypatch):
    stored = {}

    class DiskPort(MemoryPort):
        def open_local_context(self, batch_id: str, filename: str):
            path = tmp_path / filename
            stored["path"] = path
            stored["key"] = f"context/{batch_id}/{filename}"
            return path

    monkeypatch.setenv("QUOTIENT_ENVIRONMENT", "local")
    app, _port, _directory, _board = _stack(DiskPort(), environ={"QUOTIENT_ENVIRONMENT": "local"})
    with TestClient(app, client=("127.0.0.1", 9)) as local, TestClient(app, client=("8.8.8.8", 9)) as remote:
        put = local.put("/local/context/batch1/00-notes.md", content=b"# notes", headers={"Content-Type": "text/markdown", "Origin": "http://127.0.0.1:3000"})
        assert put.status_code == 200
        assert stored["path"].read_bytes() == b"# notes"
        assert remote.put("/local/context/batch1/00-notes.md", content=b"nope").status_code == 404


def test_submit_refuses_a_stored_upload_over_the_recording_cap():
    class Stored(MemoryPort):
        def upload_target(self, task_id, filename, media_type, byte_size):
            key = f"uploads/{task_id}/{filename}"
            return {"upload_url": f"http://storage.test/{key}", "method": "PUT", "headers": {"Content-Type": media_type}, "object_key": key}

        def uploaded_object(self, key):
            return {"size": 5 * 1024**3 + 1, "content_type": "video/mp4"}

    app, _port, _directory, _board = _stack(Stored())
    with TestClient(app, client=("127.0.0.1", 9)) as local, TestClient(app) as remote:
        token = _token(local)
        created = remote.post(
            "/v1/jobs",
            headers=_auth(token),
            json={
                "media": {"filename": "call.mp4", "media_type": "video/mp4", "byte_size": 10},
                "outputs": {"transcript": True},
                "stream": False,
            },
        )
        assert created.status_code == 202
        started = remote.post(f"/v1/jobs/{created.json()['job_id']}/submit", headers=_auth(token), json={"upload_complete": True})
        assert started.status_code == 400
        assert "5 GB" in started.text


def test_a_public_job_names_a_recorded_family_and_leaves_a_missing_one_empty():
    # Bugs vs Fixes
    # Bug: A public job stores the analysis and speech families, but status, transcript, analysis, and graph omit them.
    # Fix: Project a known family, and leave a missing family empty rather than inventing NIM or Fish.
    app, port, _directory, _board = _stack()
    with TestClient(app, client=("127.0.0.1", 9)) as local, TestClient(app) as remote:
        token = _token(local)
        created = remote.post("/v1/jobs", headers=_auth(token), json=_recording(transcript=True, analysis=True))
        job_id = created.json()["job_id"]
        started = remote.post(f"/v1/jobs/{job_id}/submit", headers=_auth(token), json={"upload_complete": True})
        meeting_id = started.json()["meeting_id"]
        _finish(port, meeting_id)
        port._rows[meeting_id]["model_provider"] = "groq"
        port._rows[meeting_id]["speech_provider"] = "elevenlabs"
        status = remote.get(f"/v1/jobs/{job_id}", headers=_auth(token))
        transcript = remote.get(f"/v1/jobs/{job_id}/transcript", headers=_auth(token))
        analysis = remote.get(f"/v1/jobs/{job_id}/analysis", headers=_auth(token))
        graph = remote.get(f"/v1/jobs/{job_id}/graph", headers=_auth(token))
        for body in (status.json(), transcript.json(), analysis.json(), graph.json()):
            assert body["model_provider"] == "groq"
            assert body["speech_provider"] == "elevenlabs"

        bare = remote.post("/v1/jobs", headers=_auth(token), json=_recording(transcript=True))
        bare_id = bare.json()["job_id"]
        bare_started = remote.post(f"/v1/jobs/{bare_id}/submit", headers=_auth(token), json={"upload_complete": True})
        bare_meeting = bare_started.json()["meeting_id"]
        _finish(port, bare_meeting)
        port._rows[bare_meeting].pop("model_provider", None)
        port._rows[bare_meeting].pop("speech_provider", None)
        missing = remote.get(f"/v1/jobs/{bare_id}", headers=_auth(token)).json()
        missing_transcript = remote.get(f"/v1/jobs/{bare_id}/transcript", headers=_auth(token)).json()
        assert missing["model_provider"] is None and missing["speech_provider"] is None
        assert missing_transcript["model_provider"] is None and missing_transcript["speech_provider"] is None


def test_a_public_job_names_a_recorded_purpose_and_leaves_a_missing_one_empty():
    # Bugs vs Fixes
    # Bug: A public job stores the requested purpose, but status, transcript, analysis, and graph omit it.
    # Fix: Project a recorded purpose, and leave a missing purpose empty rather than inventing one.
    app, port, _directory, _board = _stack()
    with TestClient(app, client=("127.0.0.1", 9)) as local, TestClient(app) as remote:
        token = _token(local)
        created = remote.post(
            "/v1/jobs",
            headers=_auth(token),
            json={
                **_recording(transcript=True, analysis=True),
                "context": {"purpose": "  Decide whether the Friday release holds.  "},
            },
        )
        job_id = created.json()["job_id"]
        waiting = remote.get(f"/v1/jobs/{job_id}", headers=_auth(token)).json()
        assert waiting["purpose"] == "Decide whether the Friday release holds."
        started = remote.post(f"/v1/jobs/{job_id}/submit", headers=_auth(token), json={"upload_complete": True})
        meeting_id = started.json()["meeting_id"]
        _finish(port, meeting_id)
        status = remote.get(f"/v1/jobs/{job_id}", headers=_auth(token))
        transcript = remote.get(f"/v1/jobs/{job_id}/transcript", headers=_auth(token))
        analysis = remote.get(f"/v1/jobs/{job_id}/analysis", headers=_auth(token))
        graph = remote.get(f"/v1/jobs/{job_id}/graph", headers=_auth(token))
        for body in (status.json(), transcript.json(), analysis.json(), graph.json()):
            assert body["purpose"] == "Decide whether the Friday release holds."

        bare = remote.post("/v1/jobs", headers=_auth(token), json=_recording(transcript=True))
        bare_id = bare.json()["job_id"]
        missing_waiting = remote.get(f"/v1/jobs/{bare_id}", headers=_auth(token)).json()
        assert missing_waiting["purpose"] is None
        bare_started = remote.post(f"/v1/jobs/{bare_id}/submit", headers=_auth(token), json={"upload_complete": True})
        _finish(port, bare_started.json()["meeting_id"])
        missing = remote.get(f"/v1/jobs/{bare_id}", headers=_auth(token)).json()
        missing_transcript = remote.get(f"/v1/jobs/{bare_id}/transcript", headers=_auth(token)).json()
        assert missing["purpose"] is None
        assert missing_transcript["purpose"] is None


def test_a_public_job_names_recorded_model_overrides_and_leaves_a_missing_one_empty():
    # Bugs vs Fixes
    # Bug: A public job can sit on a meeting that recorded model_overrides, but status, transcript, analysis, and graph omit them.
    # Fix: Project recorded slm and llm model ids, and leave a missing override empty rather than inventing a default model.
    app, port, _directory, _board = _stack()
    with TestClient(app, client=("127.0.0.1", 9)) as local, TestClient(app) as remote:
        token = _token(local)
        created = remote.post("/v1/jobs", headers=_auth(token), json=_recording(transcript=True, analysis=True))
        job_id = created.json()["job_id"]
        started = remote.post(f"/v1/jobs/{job_id}/submit", headers=_auth(token), json={"upload_complete": True})
        meeting_id = started.json()["meeting_id"]
        _finish(port, meeting_id)
        port._rows[meeting_id]["model_overrides"] = {"slm": "poolside/laguna-xs-2.1"}
        status = remote.get(f"/v1/jobs/{job_id}", headers=_auth(token))
        transcript = remote.get(f"/v1/jobs/{job_id}/transcript", headers=_auth(token))
        analysis = remote.get(f"/v1/jobs/{job_id}/analysis", headers=_auth(token))
        graph = remote.get(f"/v1/jobs/{job_id}/graph", headers=_auth(token))
        for body in (status.json(), transcript.json(), analysis.json(), graph.json()):
            assert body["model_overrides"] == {"slm": "poolside/laguna-xs-2.1"}

        bare = remote.post("/v1/jobs", headers=_auth(token), json=_recording(transcript=True))
        bare_id = bare.json()["job_id"]
        bare_started = remote.post(f"/v1/jobs/{bare_id}/submit", headers=_auth(token), json={"upload_complete": True})
        _finish(port, bare_started.json()["meeting_id"])
        missing = remote.get(f"/v1/jobs/{bare_id}", headers=_auth(token)).json()
        missing_transcript = remote.get(f"/v1/jobs/{bare_id}/transcript", headers=_auth(token)).json()
        assert missing["model_overrides"] is None
        assert missing_transcript["model_overrides"] is None


def test_a_public_job_names_recorded_context_names_and_leaves_a_missing_one_empty():
    # Bugs vs Fixes
    # Bug: A public job stores requested context names, but status, transcript, analysis, and graph omit them.
    # Fix: Project cleaned context names, and leave a missing name list empty rather than inventing names.
    app, port, _directory, _board = _stack()
    with TestClient(app, client=("127.0.0.1", 9)) as local, TestClient(app) as remote:
        token = _token(local)
        created = remote.post(
            "/v1/jobs",
            headers=_auth(token),
            json={
                **_recording(transcript=True, analysis=True),
                "context": {"names": ["  Ada  ", "Kai"]},
            },
        )
        job_id = created.json()["job_id"]
        waiting = remote.get(f"/v1/jobs/{job_id}", headers=_auth(token)).json()
        assert waiting["names"] == ["Ada", "Kai"]
        started = remote.post(f"/v1/jobs/{job_id}/submit", headers=_auth(token), json={"upload_complete": True})
        meeting_id = started.json()["meeting_id"]
        _finish(port, meeting_id)
        status = remote.get(f"/v1/jobs/{job_id}", headers=_auth(token))
        transcript = remote.get(f"/v1/jobs/{job_id}/transcript", headers=_auth(token))
        analysis = remote.get(f"/v1/jobs/{job_id}/analysis", headers=_auth(token))
        graph = remote.get(f"/v1/jobs/{job_id}/graph", headers=_auth(token))
        for body in (status.json(), transcript.json(), analysis.json(), graph.json()):
            assert body["names"] == ["Ada", "Kai"]

        bare = remote.post("/v1/jobs", headers=_auth(token), json=_recording(transcript=True))
        bare_id = bare.json()["job_id"]
        missing_waiting = remote.get(f"/v1/jobs/{bare_id}", headers=_auth(token)).json()
        assert missing_waiting["names"] == []
        bare_started = remote.post(f"/v1/jobs/{bare_id}/submit", headers=_auth(token), json={"upload_complete": True})
        _finish(port, bare_started.json()["meeting_id"])
        missing = remote.get(f"/v1/jobs/{bare_id}", headers=_auth(token)).json()
        missing_transcript = remote.get(f"/v1/jobs/{bare_id}/transcript", headers=_auth(token)).json()
        assert missing["names"] == []
        assert missing_transcript["names"] == []


def test_a_public_job_names_recorded_context_items_and_leaves_a_missing_one_empty():
    # Bugs vs Fixes
    # Bug: A public job can sit on a meeting that recorded context file items, but status, transcript, analysis, and graph omit them.
    # Fix: Project cleaned item name and state, never a storage key, and leave a missing item list empty rather than inventing files.
    app, port, _directory, _board = _stack()
    with TestClient(app, client=("127.0.0.1", 9)) as local, TestClient(app) as remote:
        token = _token(local)
        created = remote.post("/v1/jobs", headers=_auth(token), json=_recording(transcript=True, analysis=True))
        job_id = created.json()["job_id"]
        started = remote.post(f"/v1/jobs/{job_id}/submit", headers=_auth(token), json={"upload_complete": True})
        meeting_id = started.json()["meeting_id"]
        _finish(port, meeting_id)
        port._rows[meeting_id]["context"] = {
            "purpose": None,
            "items": [
                {
                    "name": "notes.md",
                    "status": "ready",
                    "reason": None,
                    "chars": 12,
                    "summary": "Friday notes.",
                    "key": "context/secret/00-notes.md",
                }
            ],
        }
        status = remote.get(f"/v1/jobs/{job_id}", headers=_auth(token))
        transcript = remote.get(f"/v1/jobs/{job_id}/transcript", headers=_auth(token))
        analysis = remote.get(f"/v1/jobs/{job_id}/analysis", headers=_auth(token))
        graph = remote.get(f"/v1/jobs/{job_id}/graph", headers=_auth(token))
        expected = [{"name": "notes.md", "status": "ready", "reason": None, "chars": 12, "summary": "Friday notes."}]
        for body in (status.json(), transcript.json(), analysis.json(), graph.json()):
            assert body["items"] == expected
            assert "key" not in body["items"][0]

        bare = remote.post("/v1/jobs", headers=_auth(token), json=_recording(transcript=True))
        bare_id = bare.json()["job_id"]
        missing_waiting = remote.get(f"/v1/jobs/{bare_id}", headers=_auth(token)).json()
        assert missing_waiting["items"] == []
        bare_started = remote.post(f"/v1/jobs/{bare_id}/submit", headers=_auth(token), json={"upload_complete": True})
        _finish(port, bare_started.json()["meeting_id"])
        missing = remote.get(f"/v1/jobs/{bare_id}", headers=_auth(token)).json()
        missing_transcript = remote.get(f"/v1/jobs/{bare_id}/transcript", headers=_auth(token)).json()
        assert missing["items"] == []
        assert missing_transcript["items"] == []


def test_a_public_job_names_requested_context_files_while_waiting_for_the_upload():
    # Bugs vs Fixes
    # Bug: A public job can store requested context files, but GET leaves items empty until a meeting exists, so a partner cannot see the files the job already accepted.
    # Fix: Name those requested files as pending items, never a storage key, and leave a missing file list empty.
    class ContextPort(MemoryPort):
        def prepare_context(self, subject, files):
            return {
                "batch_id": "batch1",
                "uploads": [
                    {
                        "index": index,
                        "filename": entry["filename"],
                        "upload_url": "http://127.0.0.1:9/local/context/batch1/00-notes.md",
                        "method": "PUT",
                        "headers": {"Content-Type": "text/markdown"},
                        "object_key": f"context/batch1/{index:02d}-{entry['filename']}",
                    }
                    for index, entry in enumerate(files)
                ],
            }

        def context_items(self, subject, batch_id):
            return [{"name": "notes.md", "status": "pending"}] if batch_id == "batch1" else None

    app, _port, _directory, _board = _stack(ContextPort())
    with TestClient(app, client=("127.0.0.1", 9)) as local, TestClient(app) as remote:
        token = _token(local)
        created = remote.post(
            "/v1/jobs",
            headers=_auth(token),
            json={
                **_recording(transcript=True),
                "context": {"files": [{"filename": "notes.md", "media_type": "text/markdown", "byte_size": 12}]},
            },
        )
        assert created.status_code == 202
        waiting = remote.get(f"/v1/jobs/{created.json()['job_id']}", headers=_auth(token)).json()
        expected = [{"name": "notes.md", "status": "pending", "reason": None, "chars": None, "summary": None}]
        assert created.json()["items"] == expected
        assert waiting["items"] == expected
        assert waiting["status"] == "awaiting_upload"
        assert "key" not in waiting["items"][0]
        assert "object_key" not in waiting["items"][0]


def test_a_stopped_meeting_or_job_does_not_name_an_unread_context_file_as_pending():
    # Bugs vs Fixes
    # Bug: Cancel before the context load leaves items "pending", so the Overview says "Reading" forever on a stopped meeting.
    # Fix: Read a pending item of a cancelled or failed meeting as skipped, with the plain reason.
    from quotient.graph.gate import project_meeting, summary

    reason = "Not read: the meeting stopped first."
    context = {"purpose": None, "items": [{"name": "notes.md", "status": "pending"}, {"name": "done.md", "status": "ready"}]}
    for stored in ("cancelled", "failed"):
        projected = project_meeting({"meeting_id": "m-stopped", "status": stored, "context": context})
        for block in (projected["context"], projected["graph"]["context"], summary(projected)["context"]):
            assert [(row["status"], row["reason"]) for row in block["items"]] == [("skipped", reason), ("ready", None)]
    running = project_meeting({"meeting_id": "m-running", "status": "processing", "context": context})
    assert running["context"]["items"][0]["status"] == "pending"

    class ContextPort(MemoryPort):
        def prepare_context(self, subject, files):
            upload = {"index": 0, "filename": "notes.md", "upload_url": "http://127.0.0.1:9/x", "method": "PUT", "headers": {}}
            return {"batch_id": "batch1", "uploads": [upload]}

        def context_items(self, subject, batch_id):
            return [{"name": "notes.md", "status": "pending"}]

    app, _port, _directory, _board = _stack(ContextPort())
    with TestClient(app, client=("127.0.0.1", 9)) as local, TestClient(app) as remote:
        token = _token(local)
        body = {**_recording(transcript=True), "context": {"files": [{"filename": "notes.md", "media_type": "text/markdown", "byte_size": 12}]}}
        job_id = remote.post("/v1/jobs", headers=_auth(token), json=body).json()["job_id"]
        assert remote.delete(f"/v1/jobs/{job_id}", headers=_auth(token)).status_code == 200
        cancelled = remote.get(f"/v1/jobs/{job_id}", headers=_auth(token)).json()
        assert cancelled["status"] == "cancelled"
        assert [(row["status"], row["reason"]) for row in cancelled["items"]] == [("skipped", reason)]


def test_v1_cors_echoes_the_request_origin_and_rate_limits_a_key():
    app, _port, _directory, _board = _stack(environ={"QUOTIENT_RATE_LIMIT": "2"})
    with TestClient(app, client=("127.0.0.1", 9)) as local, TestClient(app) as remote:
        token = _token(local)
        allowed = {**_auth(token), "Origin": "http://127.0.0.1:3000"}
        first = remote.get("/v1/jobs/missing", headers=allowed)
        assert first.headers.get("access-control-allow-origin") == "http://127.0.0.1:3000"
        foreign = remote.get("/v1/jobs/missing", headers={**_auth(token), "Origin": "https://evil.example"})
        assert foreign.headers.get("access-control-allow-origin") != "https://evil.example"
        limited = remote.get("/v1/jobs/missing", headers=allowed)
        assert limited.status_code == 429
        assert limited.headers.get("retry-after") == "60"
