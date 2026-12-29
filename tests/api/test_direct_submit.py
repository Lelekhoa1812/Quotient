"""Tests for direct and task-augmented submit_meeting invocations."""

import json
from starlette.testclient import TestClient
from quotient.app import create_app
from quotient.worker.memory import MemoryPort
from conftest import open_session, rpc


class _StoragePort(MemoryPort):
    def upload_target(self, task_id, filename, media_type, byte_size):
        return {
            "upload_url": f"https://s3.example.com/uploads/{task_id}/{filename}",
            "method": "PUT",
            "headers": {"Content-Type": media_type or "video/mp4"},
            "object_key": f"uploads/{task_id}/{filename}",
        }


def test_submit_meeting_direct_upload_target():
    app = create_app(auth_bypass=True, port=_StoragePort(), environ={})
    with TestClient(app) as client:
        headers = open_session(client)
        call = rpc(
            client,
            headers,
            "tools/call",
            {
                "name": "submit_meeting",
                "arguments": {"filename": "meeting.mp4", "media_type": "video/mp4"},
            },
        )
        assert "result" in call
        content = call["result"]["content"][0]["text"]
        data = json.loads(content)
        assert data["status"] == "upload_target_issued"
        assert "upload_url" in data
        assert "object_key" in data
        assert data["object_key"].startswith("uploads/")


def test_submit_meeting_direct_submit():
    port = MemoryPort()
    app = create_app(auth_bypass=True, port=port, environ={})
    with TestClient(app) as client:
        headers = open_session(client)
        call = rpc(
            client,
            headers,
            "tools/call",
            {
                "name": "submit_meeting",
                "arguments": {
                    "object_key": "derivatives/meeting.mp4",
                    "upload_complete": True,
                },
            },
        )
        assert "result" in call
        content = call["result"]["content"][0]["text"]
        data = json.loads(content)
        assert data["status"] == "submitted"
        assert "meeting_id" in data


def test_submit_meeting_task_augmented_backwards_compatible():
    port = MemoryPort()
    app = create_app(auth_bypass=True, port=port, environ={})
    with TestClient(app) as client:
        headers = open_session(client)
        call = rpc(
            client,
            headers,
            "tools/call",
            {
                "name": "submit_meeting",
                "arguments": {
                    "object_key": "derivatives/meeting.mp4",
                    "upload_complete": True,
                },
                "task": {"ttl": 3600000},
            },
        )
        assert "result" in call
        assert "task" in call["result"]
        assert "taskId" in call["result"]["task"]


def test_submit_meeting_records_a_requested_family_and_leaves_a_missing_one_empty():
    # Bugs vs Fixes
    # Bug: MemoryPort.submit accepts model_provider and speech_provider, then drops them, so get_meeting cannot name the family the partner requested.
    # Fix: Store a known requested family, and leave a missing family empty rather than inventing NIM or Fish.
    port = MemoryPort()
    app = create_app(auth_bypass=True, port=port, environ={})
    with TestClient(app) as client:
        headers = open_session(client)
        named = rpc(
            client,
            headers,
            "tools/call",
            {
                "name": "submit_meeting",
                "arguments": {
                    "object_key": "derivatives/meeting.mp4",
                    "upload_complete": True,
                    "model_provider": "groq",
                    "speech_provider": "elevenlabs",
                },
            },
        )
        meeting_id = json.loads(named["result"]["content"][0]["text"])["meeting_id"]
        meeting = rpc(client, headers, "tools/call", {"name": "get_meeting", "arguments": {"meeting_id": meeting_id}})
        body = meeting["result"]["structuredContent"]
        assert body["model_provider"] == "groq"
        assert body["speech_provider"] == "elevenlabs"

        bare = rpc(
            client,
            headers,
            "tools/call",
            {
                "name": "submit_meeting",
                "arguments": {"object_key": "derivatives/other.mp4", "upload_complete": True},
            },
        )
        bare_id = json.loads(bare["result"]["content"][0]["text"])["meeting_id"]
        missing = rpc(client, headers, "tools/call", {"name": "get_meeting", "arguments": {"meeting_id": bare_id}})
        empty = missing["result"]["structuredContent"]
        assert empty["model_provider"] is None
        assert empty["speech_provider"] is None


def test_submit_meeting_records_a_requested_purpose_and_leaves_a_missing_one_empty():
    # Bugs vs Fixes
    # Bug: MemoryPort.submit accepts purpose, then drops it, so get_meeting cannot name what the partner said the meeting is about.
    # Fix: Store a stripped purpose, and leave a missing purpose empty rather than inventing context.
    port = MemoryPort()
    app = create_app(auth_bypass=True, port=port, environ={})
    with TestClient(app) as client:
        headers = open_session(client)
        named = rpc(
            client,
            headers,
            "tools/call",
            {
                "name": "submit_meeting",
                "arguments": {
                    "object_key": "derivatives/meeting.mp4",
                    "upload_complete": True,
                    "purpose": "  Review the interview workflow  ",
                },
            },
        )
        meeting_id = json.loads(named["result"]["content"][0]["text"])["meeting_id"]
        meeting = rpc(client, headers, "tools/call", {"name": "get_meeting", "arguments": {"meeting_id": meeting_id}})
        body = meeting["result"]["structuredContent"]
        assert body["context"]["purpose"] == "Review the interview workflow"
        assert body["context"]["items"] == []

        bare = rpc(
            client,
            headers,
            "tools/call",
            {
                "name": "submit_meeting",
                "arguments": {"object_key": "derivatives/other.mp4", "upload_complete": True},
            },
        )
        bare_id = json.loads(bare["result"]["content"][0]["text"])["meeting_id"]
        missing = rpc(client, headers, "tools/call", {"name": "get_meeting", "arguments": {"meeting_id": bare_id}})
        empty = missing["result"]["structuredContent"]
        assert empty.get("context") in (None, {})


def test_submit_meeting_records_requested_context_names_and_leaves_a_missing_one_empty():
    # Bugs vs Fixes
    # Bug: submit_meeting stores context_names on the meeting row, but get_meeting strips them, so a partner cannot read back the names they requested.
    # Fix: Project cleaned context names, and leave a missing name list empty rather than inventing names.
    port = MemoryPort()
    app = create_app(auth_bypass=True, port=port, environ={})
    with TestClient(app) as client:
        headers = open_session(client)
        named = rpc(
            client,
            headers,
            "tools/call",
            {
                "name": "submit_meeting",
                "arguments": {
                    "object_key": "derivatives/meeting.mp4",
                    "upload_complete": True,
                    "context_names": ["  Acme  ", "Kollab"],
                },
            },
        )
        meeting_id = json.loads(named["result"]["content"][0]["text"])["meeting_id"]
        meeting = rpc(client, headers, "tools/call", {"name": "get_meeting", "arguments": {"meeting_id": meeting_id}})
        body = meeting["result"]["structuredContent"]
        assert body["context"]["names"] == ["Acme", "Kollab"]

        bare = rpc(
            client,
            headers,
            "tools/call",
            {
                "name": "submit_meeting",
                "arguments": {"object_key": "derivatives/other.mp4", "upload_complete": True},
            },
        )
        bare_id = json.loads(bare["result"]["content"][0]["text"])["meeting_id"]
        missing = rpc(client, headers, "tools/call", {"name": "get_meeting", "arguments": {"meeting_id": bare_id}})
        empty = missing["result"]["structuredContent"]
        assert empty.get("context") in (None, {})


def test_submit_meeting_records_requested_model_overrides_and_leaves_a_missing_one_empty():
    # Bugs vs Fixes
    # Bug: MemoryPort.submit accepts model_overrides, then drops them, and get_meeting never names a recorded override, so a partner cannot read back the models they requested.
    # Fix: Store requested slm and llm model ids, project them on get_meeting, and leave a missing override empty rather than inventing a default model.
    port = MemoryPort()
    app = create_app(auth_bypass=True, port=port, environ={})
    with TestClient(app) as client:
        headers = open_session(client)
        named = rpc(
            client,
            headers,
            "tools/call",
            {
                "name": "submit_meeting",
                "arguments": {
                    "object_key": "derivatives/meeting.mp4",
                    "upload_complete": True,
                    "model_provider": "nim",
                    "model_overrides": {"slm": "poolside/laguna-xs-2.1"},
                },
            },
        )
        meeting_id = json.loads(named["result"]["content"][0]["text"])["meeting_id"]
        meeting = rpc(client, headers, "tools/call", {"name": "get_meeting", "arguments": {"meeting_id": meeting_id}})
        body = meeting["result"]["structuredContent"]
        assert body["model_overrides"] == {"slm": "poolside/laguna-xs-2.1"}

        bare = rpc(
            client,
            headers,
            "tools/call",
            {
                "name": "submit_meeting",
                "arguments": {"object_key": "derivatives/other.mp4", "upload_complete": True},
            },
        )
        bare_id = json.loads(bare["result"]["content"][0]["text"])["meeting_id"]
        missing = rpc(client, headers, "tools/call", {"name": "get_meeting", "arguments": {"meeting_id": bare_id}})
        empty = missing["result"]["structuredContent"]
        assert empty["model_overrides"] is None


def test_submit_meeting_refuses_an_unowned_upload_and_a_playback_copy():
    port = MemoryPort()
    app = create_app(auth_bypass=True, port=port, environ={})
    with TestClient(app) as client:
        headers = open_session(client)
        stolen = rpc(
            client,
            headers,
            "tools/call",
            {"name": "submit_meeting", "arguments": {"object_key": "uploads/demo/call.mp4", "upload_complete": True}},
        )
        assert stolen["result"]["isError"] is True
        playback = rpc(
            client,
            headers,
            "tools/call",
            {"name": "submit_meeting", "arguments": {"object_key": "derivatives/AbCdEf-0.mp4", "upload_complete": True}},
        )
        assert playback["result"]["isError"] is True


def test_read_graph_and_the_graph_resource_name_recorded_context_and_leave_a_missing_one_empty():
    # Bugs vs Fixes
    # Bug: get_meeting names recorded purpose, names, and items, but read_graph and the graph resource omit that block, so a partner who reads the graph cannot see the reference material the analysis was given.
    # Fix: Project the cleaned context block on the graph, copy it onto the first read_graph page, and leave a missing block empty rather than inventing purpose or items.
    port = MemoryPort()
    app = create_app(auth_bypass=True, port=port, environ={})
    with TestClient(app) as client:
        headers = open_session(client)
        named = rpc(
            client,
            headers,
            "tools/call",
            {
                "name": "submit_meeting",
                "arguments": {
                    "object_key": "derivatives/meeting.mp4",
                    "upload_complete": True,
                    "purpose": "  Review the interview workflow  ",
                    "context_names": ["  Acme  ", "Kollab"],
                },
            },
        )
        meeting_id = json.loads(named["result"]["content"][0]["text"])["meeting_id"]
        port._rows[meeting_id]["context"] = {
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
        }
        meeting = rpc(client, headers, "tools/call", {"name": "get_meeting", "arguments": {"meeting_id": meeting_id}})
        expected = meeting["result"]["structuredContent"]["context"]
        assert expected["purpose"] == "Review the interview workflow"
        assert expected["names"] == ["Acme", "Kollab"]
        assert expected["items"][0]["name"] == "notes.md"
        assert "key" not in expected["items"][0]

        graph = rpc(client, headers, "tools/call", {"name": "read_graph", "arguments": {"meeting_id": meeting_id}})
        page = graph["result"]["structuredContent"]
        assert page["context"] == expected
        assert "key" not in json.dumps(page["context"])

        resource = rpc(
            client,
            headers,
            "resources/read",
            {"uri": f"quotient://meetings/{meeting_id}/graph"},
        )
        body = json.loads(resource["result"]["contents"][0]["text"])
        assert body["context"] == expected
        assert "key" not in json.dumps(body["context"])

        bare = rpc(
            client,
            headers,
            "tools/call",
            {
                "name": "submit_meeting",
                "arguments": {"object_key": "derivatives/other.mp4", "upload_complete": True},
            },
        )
        bare_id = json.loads(bare["result"]["content"][0]["text"])["meeting_id"]
        missing = rpc(client, headers, "tools/call", {"name": "read_graph", "arguments": {"meeting_id": bare_id}})
        empty = missing["result"]["structuredContent"]
        assert empty.get("context") in (None, {})
        missing_resource = rpc(
            client,
            headers,
            "resources/read",
            {"uri": f"quotient://meetings/{bare_id}/graph"},
        )
        missing_body = json.loads(missing_resource["result"]["contents"][0]["text"])
        assert missing_body.get("context") in (None, {})
