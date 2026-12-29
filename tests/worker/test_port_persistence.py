import subprocess
import importlib.util
import json
from pathlib import Path
from types import SimpleNamespace


def _port_module():
    path = Path(__file__).resolve().parents[2] / "apps" / "worker" / "quotient" / "port.py"
    spec = importlib.util.spec_from_file_location("worker_port_persistence_test", path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def _port_type():
    return _port_module().Port


def test_local_bypass_opens_a_meeting_stored_under_the_portal_subject(tmp_path, monkeypatch):
    monkeypatch.setenv("QUOTIENT_ENVIRONMENT", "local")
    Port = _port_type()
    state = tmp_path / "meetings.json"
    state.write_text(json.dumps({
        "version": 1,
        "meetings": [{
            "meeting_id": "stored",
            "subject": "portal",
            "status": "needs_review",
            "idempotency_key": None,
            "artifacts": {},
            "spans": [],
        }],
    }))
    port = Port(None, None, None, None, state_path=state)
    row = port.meeting("stored", "local-dev")
    assert row is not None and row["meeting_id"] == "stored"
    assert port.list_meetings("local-dev")[0]["meeting_id"] == "stored"


def test_local_port_restores_completed_meetings_and_marks_interrupted_work(tmp_path):
    Port = _port_type()
    state = tmp_path / "meetings.json"
    port = Port(None, None, None, None, state_path=state)
    port._rows["done"] = {
        "meeting_id": "done",
        "subject": "person@example.test",
        "status": "needs_review",
        "idempotency_key": "request-1",
        "artifacts": {"exports": "ready"},
        "spans": [],
    }
    port._rows["busy"] = {
        "meeting_id": "busy",
        "subject": "person@example.test",
        "status": "working",
        "idempotency_key": None,
        "artifacts": {"exports": "not_run"},
        "spans": [],
    }
    with port._lock:
        port._save_locked()

    restored = Port(None, None, None, None, state_path=state)
    assert restored.meeting("done", "person@example.test")["status"] == "needs_review"
    interrupted = restored.meeting("busy", "person@example.test")
    assert interrupted["status"] == "failed"
    assert "restarted" in interrupted["failure_message"]
    assert restored._idempotency[("person@example.test", "request-1")] == "done"
    # Export bytes are in-memory, so stale ready state must not survive restart.
    assert interrupted["artifacts"]["exports"] == "not_run"
    assert json.loads(state.read_text())["version"] == 1


def test_media_url_is_owner_scoped_and_uses_local_minio_credentials(tmp_path, monkeypatch):
    Port = _port_type()
    port = Port(None, None, None, None, state_path=tmp_path / "state.json")
    port._rows["m1"] = {"meeting_id": "m1", "subject": "owner", "status": "ready", "object_key": "derivatives/source.mp4"}
    calls = []
    monkeypatch.setattr(
        "subprocess.run",
        lambda command, **kwargs: calls.append((command, kwargs))
        or SimpleNamespace(returncode=0, stdout="http://127.0.0.1:9000/signed", stderr=""),
    )
    monkeypatch.setenv("QUOTIENT_ENVIRONMENT", "local")
    monkeypatch.setenv("QUOTIENT_MEDIA_BUCKET", "axion-meeting-local")
    monkeypatch.setenv("QUOTIENT_S3_ENDPOINT_URL", "http://127.0.0.1:9000")
    monkeypatch.setenv("QUOTIENT_S3_ACCESS_KEY_ID", "minio-user")
    monkeypatch.setenv("QUOTIENT_S3_SECRET_ACCESS_KEY", "minio-secret")

    assert port.media_url("m1", "other") is None
    assert calls == []
    assert port.media_url("m1", "owner") == "http://127.0.0.1:9000/signed"
    command, options = [call for call in calls if "presign" in call[0]][0]
    assert "--expires-in" in command and command[command.index("--expires-in") + 1] == "3600"
    assert options["env"]["AWS_ACCESS_KEY_ID"] == "minio-user"
    assert options["env"]["AWS_SECRET_ACCESS_KEY"] == "minio-secret"


def test_local_startup_queues_interrupted_analysis_for_automatic_resume(tmp_path, monkeypatch):
    module = _port_module()
    state = tmp_path / "meetings.json"
    state.write_text(json.dumps({"version": 1, "meetings": [{
        "meeting_id": "resume-me",
        "subject": "owner",
        "object_key": "derivatives/source.mp4",
        "context_names": [],
        "status": "working",
        "failure_message": None,
        "progress_message": "Extracting claims from the transcript",
        "artifacts": {"ledger": "ready", "exports": "not_run"},
        "spans": [],
        "claims": [],
    }]}))
    scheduled = []

    class FakeThread:
        def __init__(self, *, target, args, name, daemon):
            scheduled.append((target, args, name, daemon))

        def start(self):
            pass

    monkeypatch.setattr(module.threading, "Thread", FakeThread)
    port = module.Port(None, None, None, None, state_path=state, resume_interrupted=True)
    row = port.meeting("resume-me", "owner")
    assert row["status"] == "queued"
    assert row["failure_message"] is None
    assert row["progress_message"] == "Restarting analysis from the source after the local app restarted"
    assert port._work_queue.get_nowait() == "resume-me"
    assert any(s[2] == "quotient-analysis-worker" for s in scheduled)


def _presign_keys(tmp_path, monkeypatch, *, own_copy_exists):
    Port = _port_type()
    port = Port(None, None, None, None, state_path=tmp_path / "state.json")
    port._rows["m1"] = {"meeting_id": "m1", "subject": "owner", "status": "ready", "object_key": "derivatives/source.mp4"}
    signed = []

    def run(command, **kwargs):
        if "head-object" in command:
            ok = own_copy_exists and command[command.index("--key") + 1] == "derivatives/m1-0.mp4"
            return SimpleNamespace(returncode=0 if ok else 254, stdout="", stderr="")
        signed.append(command[command.index("presign") + 1])
        return SimpleNamespace(returncode=0, stdout="http://127.0.0.1:9000/signed", stderr="")

    monkeypatch.setattr("subprocess.run", run)
    monkeypatch.setenv("QUOTIENT_ENVIRONMENT", "local")
    monkeypatch.setenv("QUOTIENT_MEDIA_BUCKET", "axion-meeting-local")
    monkeypatch.setenv("QUOTIENT_S3_ENDPOINT_URL", "http://127.0.0.1:9000")
    assert port.media_url("m1", "owner")
    return signed


def test_local_playback_signs_the_per_meeting_upload_when_the_submitted_key_is_not_in_the_bucket(tmp_path, monkeypatch):
    assert _presign_keys(tmp_path, monkeypatch, own_copy_exists=True) == ["s3://axion-meeting-local/derivatives/m1-0.mp4"]


def test_local_playback_falls_back_to_the_submitted_key(tmp_path, monkeypatch):
    assert _presign_keys(tmp_path, monkeypatch, own_copy_exists=False) == ["s3://axion-meeting-local/derivatives/source.mp4"]


def test_local_playback_uses_the_disk_file_when_there_is_no_s3_endpoint(tmp_path, monkeypatch):
    Port = _port_type()
    port = Port(None, None, None, None, state_path=tmp_path / "state.json")
    port._rows["m1"] = {"meeting_id": "m1", "subject": "owner", "status": "needs_review", "object_key": "derivatives/source.mp4"}
    source = tmp_path / "source.mp4"
    source.write_bytes(b"video")

    def boom(*_args, **_kwargs):
        raise AssertionError("aws presign")

    monkeypatch.setattr("subprocess.run", boom)
    monkeypatch.setenv("QUOTIENT_ENVIRONMENT", "local")
    monkeypatch.delenv("QUOTIENT_S3_ENDPOINT_URL", raising=False)
    monkeypatch.setattr("loop.ingest.resolve_object", lambda _key: source)
    assert port.media_url("m1", "owner") == "http://127.0.0.1:8080/local/media/m1"
    assert port.local_media_path("m1") == source
    assert port.media_url("m1", "other") is None


def test_aws_playback_signs_the_submitted_key_without_probing(tmp_path, monkeypatch):
    Port = _port_type()
    port = Port(None, None, None, None, state_path=tmp_path / "state.json")
    port._rows["m1"] = {"meeting_id": "m1", "subject": "owner", "status": "ready", "object_key": "derivatives/source.mp4"}
    calls = []
    monkeypatch.setattr(
        "subprocess.run",
        lambda command, **kwargs: calls.append(command) or SimpleNamespace(returncode=0, stdout="https://s3/signed", stderr=""),
    )
    monkeypatch.setenv("QUOTIENT_MEDIA_BUCKET", "prod-bucket")
    monkeypatch.delenv("QUOTIENT_S3_ENDPOINT_URL", raising=False)
    assert port.media_url("m1", "owner") == "https://s3/signed"
    assert len(calls) == 1 and calls[0][calls[0].index("presign") + 1] == "s3://prod-bucket/derivatives/source.mp4"


def test_public_failures_are_plain_sentences_without_paths_or_commands(capsys):
    module = _port_module()
    bad = subprocess.CalledProcessError(1, ["ffprobe", "-v", "error", "/Users/someone/derivatives/x.mp4"])
    assert module._public_failure(bad) == "This file is not a readable audio or video recording."
    assert module._public_failure(FileNotFoundError("media object is not on disk")) == "The recording could not be found."
    from media.storage import TooLarge

    assert "larger" in module._public_failure(TooLarge("the stored object is larger than allowed")).lower()
    assert "content filters" not in module._public_failure(RuntimeError("validationException: RequestId=abc blocked by our content filters"))
    for exc in (bad, RuntimeError("AKIA secret Bearer x"), KeyError("k")):
        text = module._public_failure(exc)
        assert "/Users" not in text and "AKIA" not in text and "Bearer" not in text and "ffprobe" not in text
    # the raw detail goes to the log, not the row
    assert "/Users/someone" in capsys.readouterr().err


def test_missing_model_access_is_not_reported_as_a_generic_retry(capsys):
    from bedrock.chat import ChatUnavailable
    from errors import NotInvocable

    module = _port_module()
    denied = module._public_failure(NotInvocable("secret-model", "AccessDeniedException"))
    missing_model = module._public_failure(NotInvocable("secret-model", "ResourceNotFoundException"))
    fish_missing = module._public_failure(NotInvocable("scribe", "fish-unavailable"))
    eleven_missing = module._public_failure(NotInvocable("scribe", "elevenlabs-unavailable"))
    groq_missing = module._public_failure(ChatUnavailable("No Groq key is configured."))
    openrouter_missing = module._public_failure(ChatUnavailable("No OpenRouter key is configured."))
    no_model = module._public_failure(NotInvocable("", "no-model"))
    fish_exhausted = module._public_failure(NotInvocable("scribe", "fish-exhausted: HTTP 401"))
    eleven_exhausted = module._public_failure(NotInvocable("scribe", "elevenlabs-exhausted: HTTP 403"))
    groq_exhausted = module._public_failure(NotInvocable("secret-model", "groq-exhausted: 429"))
    openrouter_exhausted = module._public_failure(NotInvocable("secret-model", "openrouter-exhausted: 401"))

    assert denied == "The analysis service did not accept this computer's key. Check the key in Settings, then start the analysis again."
    assert missing_model == "The analysis model is not available on this account. Choose another service in Settings, then start the analysis again."
    assert fish_missing == "Fish Audio is not set up on this server. Add the Fish Audio key in Settings, or choose another transcription service."
    assert eleven_missing == "ElevenLabs is not set up on this server. Add the ElevenLabs key in Settings, or choose another transcription service."
    assert groq_missing == "Groq is not set up on this server. Add the Groq key in Settings, or choose another family in Settings."
    assert openrouter_missing == "OpenRouter is not set up on this server. Add the OpenRouter key in Settings, or choose another family in Settings."
    assert no_model == "The chosen analysis service has no model configured. Choose another service in Settings."
    assert fish_exhausted == "Fish Audio did not answer after trying every key. Try again, or choose another transcription service in Settings."
    assert eleven_exhausted == "ElevenLabs did not answer after trying every key. Try again, or choose another transcription service in Settings."
    assert groq_exhausted == "Groq did not answer after trying every model and key. Try again, or choose another family in Settings."
    assert openrouter_exhausted == "OpenRouter did not answer after trying every model and key. Try again, or choose another family in Settings."
    for text in (
        denied,
        missing_model,
        fish_missing,
        eleven_missing,
        groq_missing,
        openrouter_missing,
        no_model,
        fish_exhausted,
        eleven_exhausted,
        groq_exhausted,
        openrouter_exhausted,
    ):
        assert "secret-model" not in text
        assert "AccessDenied" not in text
        assert "HTTP" not in text
    err = capsys.readouterr().err
    assert "secret-model" in err


def test_an_unavailable_or_unpinned_model_is_not_reported_as_a_generic_retry(capsys):
    from errors import NotInvocable

    module = _port_module()
    unavailable = "The analysis model is not available on this account. Choose another service in Settings, then start the analysis again."
    unpinned = "The chosen analysis service has no model configured. Choose another service in Settings."
    not_ready = "The analysis model is not ready yet. Wait a few minutes, then start the analysis again."

    assert module._public_failure(NotInvocable("secret-model", "ValidationException")) == unavailable
    assert module._public_failure(NotInvocable("secret-model", "HTTP404")) == unavailable
    assert module._public_failure(NotInvocable("secret-model", "unpinned-role")) == unpinned
    assert module._public_failure(NotInvocable("secret-model", "ModelNotReadyException")) == not_ready
    for text in (unavailable, unpinned, not_ready):
        assert "secret-model" not in text
        assert "ValidationException" not in text
        assert "unpinned-role" not in text
    err = capsys.readouterr().err
    assert "secret-model" in err


def test_a_foreign_evidence_span_is_not_reported_as_a_generic_retry(capsys):
    from errors import SchemaRejected

    module = _port_module()
    text = module._public_failure(SchemaRejected("evidence span meeting_id does not match this meeting"))
    assert text == "The analysis opened evidence that does not belong to this meeting. Start the analysis again."
    assert "meeting_id" not in text
    err = capsys.readouterr().err
    assert "SchemaRejected" in err


def test_a_missing_bedrock_key_is_not_reported_as_a_generic_retry(capsys):
    from bedrock.wire import BedrockUnavailable

    module = _port_module()
    text = module._public_failure(BedrockUnavailable("Bedrock API key is not configured"))
    assert text == "AWS Bedrock is not set up on this server. Sign in to AWS, or choose another service in Settings."
    leftover = module._public_failure(RuntimeError("Bedrock API key is not configured"))
    assert leftover == text
    err = capsys.readouterr().err
    assert "BedrockUnavailable" in err or "RuntimeError" in err


def test_a_storage_upload_failure_is_not_reported_as_a_generic_retry(capsys):
    module = _port_module()
    expired = module._public_failure(RuntimeError("S3 upload failed: AWS session expired; reauthenticate with `aws login`"))
    denied = module._public_failure(RuntimeError("S3 upload failed: AWS credentials lack permission to upload the media object"))
    unreachable = module._public_failure(RuntimeError("S3 upload failed: S3 endpoint could not be reached; check endpoint and network connectivity"))
    failed = module._public_failure(RuntimeError("S3 upload failed: check AWS credentials, bucket configuration, and upload permissions"))
    local = module._public_failure(RuntimeError("Local S3 credentials must include both access and secret keys"))
    bucket = module._public_failure(RuntimeError("QUOTIENT_MEDIA_BUCKET must be configured outside local development"))
    sign_in = "The analysis service did not accept this computer's sign-in. Sign in to AWS again, then start the analysis again."
    stored = "The recording could not be stored. Please try again."
    setup = "Storage is not set up on this server. Please try again later."
    assert expired == sign_in
    assert denied == sign_in
    assert unreachable == stored
    assert failed == stored
    assert local == setup
    assert bucket == setup
    for text in (expired, denied, unreachable, failed, local, bucket):
        assert "aws login" not in text
        assert "QUOTIENT_" not in text
        assert "S3" not in text
    err = capsys.readouterr().err
    assert "S3 upload failed" in err


def test_nothing_transcribed_is_not_reported_as_a_generic_retry(capsys):
    module = _port_module()
    missed = module._public_failure(RuntimeError("nothing could be transcribed: vendor closed the stream"))
    denied = module._public_failure(RuntimeError("nothing could be transcribed: sonic HTTP 403: check the configured AWS identity"))
    speech = "No speech could be transcribed from this recording. Check that it has clear audio and try again."
    sign_in = "The analysis service did not accept this computer's key. Check the key in Settings, then start the analysis again."
    assert missed == speech
    assert denied == sign_in
    assert "vendor closed" not in missed
    err = capsys.readouterr().err
    assert "nothing could be transcribed" in err


def test_a_missing_duration_is_not_reported_as_a_generic_retry(capsys):
    module = _port_module()
    missing = module._public_failure(RuntimeError("ffprobe did not report a duration"))
    unread = module._public_failure(ValueError("ffprobe found neither an audio nor a video stream"))
    sentence = "This file is not a readable audio or video recording."
    assert missing == sentence
    assert unread == sentence
    assert "ffprobe" not in missing
    err = capsys.readouterr().err
    assert "ffprobe did not report a duration" in err


def test_an_http2_negotiation_failure_is_not_reported_as_missing_speech(capsys):
    module = _port_module()
    direct = module._public_failure(RuntimeError("Bedrock did not negotiate HTTP/2 for Sonic"))
    wrapped = module._public_failure(RuntimeError("nothing could be transcribed: Bedrock did not negotiate HTTP/2 for Sonic"))
    sentence = "The analysis service is temporarily unavailable. Wait a few minutes, then start the analysis again."
    assert direct == sentence
    assert wrapped == sentence
    assert "HTTP/2" not in direct
    assert "HTTP/2" not in wrapped
    err = capsys.readouterr().err
    assert "did not negotiate HTTP/2" in err


def test_a_queued_claim_in_the_brief_is_not_reported_as_a_generic_retry(capsys):
    module = _port_module()
    text = module._public_failure(RuntimeError("a queued claim entered the brief"))
    sentence = "The analysis published a claim that still needs review. Start the analysis again."
    assert text == sentence
    assert "queued claim" not in text
    err = capsys.readouterr().err
    assert "a queued claim entered the brief" in err


def test_an_unfinished_picture_scan_is_not_reported_as_a_generic_retry(capsys):
    module = _port_module()
    unfinished = module._public_failure(RuntimeError("Pegasus length continuation did not finish"))
    sentence = "The picture analysis did not finish. Start the analysis again."
    assert unfinished == sentence
    assert "Pegasus" not in unfinished
    err = capsys.readouterr().err
    assert "Pegasus length continuation did not finish" in err


def test_an_empty_recording_is_not_reported_as_a_missing_recording(capsys):
    module = _port_module()
    empty = module._public_failure(FileNotFoundError("the uploaded recording is empty"))
    missing = module._public_failure(FileNotFoundError("media object is not on disk"))
    assert empty == "This recording is empty, so there is nothing to transcribe."
    assert missing == "The recording could not be found."
    err = capsys.readouterr().err
    assert "the uploaded recording is empty" in err


def test_a_storage_outage_is_not_reported_as_a_missing_recording(capsys):
    from media.storage import StorageUnavailable

    module = _port_module()
    storage = module._public_failure(StorageUnavailable("object storage could not be reached"))
    missing = module._public_failure(FileNotFoundError("the uploaded recording could not be read from storage"))
    assert storage == "The recording could not be read from storage. Please try again."
    assert missing == "The recording could not be found."
    assert "StorageUnavailable" not in storage
    err = capsys.readouterr().err
    assert "StorageUnavailable" in err


def test_a_model_host_outage_or_skipped_pass_is_not_reported_as_a_generic_retry(capsys):
    from errors import DimensionSkipped, NotInvocable

    module = _port_module()
    unavailable = "The analysis service is temporarily unavailable. Wait a few minutes, then start the analysis again."
    skipped = "The analysis did not finish every required pass. Start the analysis again."
    host = module._public_failure(RuntimeError("InternalServerException: boom"))
    model = module._public_failure(RuntimeError("ModelErrorException: model failed"))
    http500 = module._public_failure(RuntimeError("HTTP500"))
    http503 = module._public_failure(NotInvocable("secret-model", "HTTP503"))
    dimension = module._public_failure(DimensionSkipped("skipped dimensions: lens_gap"))
    assert host == unavailable
    assert model == unavailable
    assert http500 == unavailable
    assert http503 == unavailable
    assert dimension == skipped
    for text in (host, model, http500, http503, dimension):
        assert "secret-model" not in text
        assert "InternalServerException" not in text
        assert "HTTP500" not in text
        assert "lens_gap" not in text
    err = capsys.readouterr().err
    assert "InternalServerException" in err


def test_a_busy_or_oversized_analysis_is_not_reported_as_a_generic_retry(capsys):
    from errors import InputTooLarge, PinMismatch

    module = _port_module()
    oversized = module._public_failure(InputTooLarge("assembled input estimates above 272000 tokens"))
    busy = module._public_failure(RuntimeError("ThrottlingException: Rate exceeded"))
    unavailable = module._public_failure(RuntimeError("ServiceUnavailableException: try later"))
    pinned = module._public_failure(PinMismatch("meeting.digest.v1 is pinned to model_role 'llm'"))
    assert oversized == "This meeting is too large for one analysis pass. Remove some reference documents, then start the analysis again."
    assert busy == "The analysis service is busy. Wait a minute, then start the analysis again."
    assert unavailable == "The analysis service is temporarily unavailable. Wait a few minutes, then start the analysis again."
    assert pinned == "The analysis service is not configured correctly on this server."
    for text in (oversized, busy, unavailable, pinned):
        assert "272000" not in text
        assert "ThrottlingException" not in text
        assert "ServiceUnavailableException" not in text
        assert "meeting.digest.v1" not in text
    err = capsys.readouterr().err
    assert "ThrottlingException" in err


def test_a_missing_registry_is_not_reported_as_a_missing_recording(capsys):
    from errors import RegistryMissing

    module = _port_module()
    text = module._public_failure(RegistryMissing("meeting.digest.v1"))
    assert text == "The analysis contracts are not available on this server. Please try again later."
    assert "meeting.digest.v1" not in text
    err = capsys.readouterr().err
    assert "meeting.digest.v1" in err


def test_a_denied_aws_sign_in_is_not_reported_as_a_generic_retry(capsys):
    from errors import NotInvocable

    module = _port_module()
    sign_in = "The analysis service did not accept this computer's key. Check the key in Settings, then start the analysis again."
    denied = module._public_failure(RuntimeError("AccessDeniedException: User is not authorized to perform: bedrock:InvokeModel"))
    forbidden = module._public_failure(NotInvocable("secret-model", "HTTP403"))
    unauthorized = module._public_failure(NotInvocable("secret-model", "HTTP401"))
    expired = module._public_failure(RuntimeError("UnrecognizedClientException: The security token included in the request is invalid"))
    assert denied == sign_in
    assert forbidden == sign_in
    assert unauthorized == sign_in
    assert expired == sign_in
    for text in (denied, forbidden, unauthorized, expired):
        assert "secret-model" not in text
        assert "AccessDenied" not in text
        assert "HTTP" not in text
    err = capsys.readouterr().err
    assert "secret-model" in err


def test_checkpoint_keys_are_scoped_by_subject_so_one_tenant_cannot_replay_anothers_analysis(tmp_path):
    seen = []

    def quality_run(ledger, model, registry, checkpoints, key, **kwargs):
        seen.append(key)
        return SimpleNamespace(status="needs_review")

    Port = _port_type()
    port = Port(quality_run, {}, None, None, state_path=tmp_path / "state.json")
    for meeting_id, subject in (("m1", "alice"), ("m2", "bob")):
        port._rows[meeting_id] = {
            "meeting_id": meeting_id, "subject": subject, "status": "queued",
            "idempotency_key": "weekly", "updated_at": "", "artifacts": {},
        }
    for meeting_id in ("m1", "m2"):
        try:
            port.run_quality(SimpleNamespace(meeting_id=meeting_id), None, None)
        except Exception:
            pass  # projection of the stub result is not under test; the key is
    assert len(seen) == 2 and seen[0] != seen[1]
    assert all("weekly" in key for key in seen)


def test_no_media_url_is_signed_for_a_meeting_that_never_ingested_anything(tmp_path, monkeypatch):
    Port = _port_type()
    port = Port(None, None, None, None, state_path=tmp_path / "state.json")
    # a client names an object_key it does not own; the submission failed before any ingest
    port._rows["m1"] = {"meeting_id": "m1", "subject": "owner", "status": "failed", "spans": [], "object_key": "derivatives/someone-elses.mp4"}
    called = []
    monkeypatch.setattr("subprocess.run", lambda *a, **k: called.append(a) or SimpleNamespace(returncode=0, stdout="http://x/s", stderr=""))
    monkeypatch.setenv("QUOTIENT_MEDIA_BUCKET", "bucket")
    assert port.media_url("m1", "owner") is None
    assert called == []


def test_a_restart_loop_cannot_resume_the_same_meeting_forever(tmp_path):
    import json as _json

    module = _port_module()
    state = tmp_path / "meetings.json"
    row = {"meeting_id": "loop", "subject": "owner", "object_key": "derivatives/x.mp4", "context_names": [], "status": "working", "resumes": 2, "artifacts": {}, "spans": [], "claims": []}
    state.write_text(_json.dumps({"version": 1, "meetings": [row]}))
    scheduled = []

    class FakeThread:
        def __init__(self, **kwargs):
            scheduled.append(kwargs)

        def start(self):
            pass

    import types

    original = module.threading.Thread
    module.threading.Thread = FakeThread
    try:
        port = module.Port(None, None, None, None, state_path=state, resume_interrupted=True)
    finally:
        module.threading.Thread = original
    fresh = port.meeting("loop", "owner")
    assert fresh["status"] == "failed"
    assert "interrupted too many times" in fresh["failure_message"]
    resume_threads = [s for s in scheduled if s.get("name") not in {"quotient-analysis-worker", "quotient-s3-saver"}]
    assert resume_threads == []


def test_claim_rows_keep_the_verdict_diagnostics_but_the_api_view_does_not_expose_them():
    module = _port_module()
    from graph.state import Claim

    claim = Claim(
        id="c1", meeting_id="m", kind="decision", proposition="p", paraphrase="p", quote="q",
        status="gap", span_id="s1", sol_label="entails", luna_label="neutral", searched_ids=["s1"], opened_ids=["s1", "s2"],
    )
    verdict = module._claim_row(claim)["verdict"]
    assert verdict == {"sol": "entails", "luna": "neutral", "searched": 1, "opened": 2, "search_matches_open": False, "quote_resolved": True, "contradiction": False}


def test_a_budget_cap_deny_is_not_reported_as_a_sign_in_failure(capsys):
    module = _port_module()
    sonic = module._public_failure(RuntimeError("sonic HTTP 403: BedrockBudgetHardCapDeny"))
    converse = module._public_failure(RuntimeError(
        "AccessDeniedException: User is not authorized to perform: bedrock:InvokeModel "
        "with an explicit deny in an identity-based policy: BedrockBudgetHardCapDeny"
    ))
    sign_in = module._public_failure(RuntimeError(
        "sonic HTTP 403: check the configured AWS identity, Sonic model access, and bidirectional-stream permission"
    ))
    sentence = "This AWS account has reached its spending cap for the analysis service. Raise the budget, or wait for it to reset, then start the analysis again."
    assert sonic == sentence
    assert converse == sentence
    assert "Check the key in Settings" in sign_in
    assert "BedrockBudgetHardCapDeny" not in sonic
    assert "BedrockBudgetHardCapDeny" not in converse
    err = capsys.readouterr().err
    assert "BedrockBudgetHardCapDeny" in err


def test_a_rejected_sign_in_gets_an_actionable_sentence():
    module = _port_module()
    text = module._public_failure(RuntimeError("sonic HTTP 403: check the configured AWS identity, Sonic model access, and bidirectional-stream permission"))
    assert "Check the key in Settings" in text and "HTTP" not in text


def test_a_denied_nim_or_fish_call_does_not_ask_to_sign_in_to_aws(capsys):
    from errors import NotInvocable

    module = _port_module()
    sentence = "The analysis service did not accept this computer's key. Check the key in Settings, then start the analysis again."
    nim = module._public_failure(NotInvocable("secret-model", "http401"))
    nim_runtime = module._public_failure(RuntimeError("NIM HTTP 401"))
    fish = module._public_failure(RuntimeError("Fish Audio HTTP 403"))
    stored = module._public_failure(RuntimeError("S3 upload failed: AWS session expired; reauthenticate with `aws login`"))
    assert nim == sentence
    assert nim_runtime == sentence
    assert fish == sentence
    assert "AWS" not in nim and "AWS" not in nim_runtime and "AWS" not in fish
    assert stored == "The analysis service did not accept this computer's sign-in. Sign in to AWS again, then start the analysis again."
    err = capsys.readouterr().err
    assert "http401" in err or "HTTP 401" in err


def test_repeated_text_edits_keep_one_revision_per_span_and_the_ledger_stays_small(tmp_path):
    module = _port_module()
    port = module.Port(None, None, None, None, state_path=tmp_path / "meetings.json")
    port._rows["m1"] = {
        "meeting_id": "m1", "subject": "me", "status": "needs_review", "idempotency_key": None, "artifacts": {"exports": "not_run"},
        "revisions": [{"span_id": "s1", "scope": "span", "display_name": "Lee", "at": "t"}],
        "spans": [{"span_id": "s1", "text": "a"}, {"span_id": "s2", "text": "b"}],
    }
    for number in range(300):
        port.revise_text("m1", "me", "s1", f"edit {number}")
    port.revise_text("m1", "me", "s2", "other")
    revisions = port._rows["m1"]["revisions"]
    assert [(item["span_id"], item.get("text")) for item in revisions] == [("s1", None), ("s1", "edit 299"), ("s2", "other")]  # the rename is kept
    spans = [{"span_id": "s1", "text": "model"}, {"span_id": "s2", "text": "model"}]
    module.apply_text_edits(port._rows["m1"], spans)
    assert [span["text"] for span in spans] == ["edit 299", "other"]  # the newest correction still wins on re-analysis
    assert (tmp_path / "meetings.json").stat().st_size < 3000


def test_a_ledger_that_is_damaged_or_the_wrong_shape_is_refused_and_left_exactly_as_found(tmp_path):
    import pytest

    module = _port_module()
    good = {"meeting_id": "m1", "subject": "me", "status": "needs_review", "artifacts": {}, "spans": [], "revisions": []}
    bad_files = {
        "list": json.dumps([good]),  # was read as empty and then rewritten as empty: every meeting silently erased
        "null": "null", "string": '"x"', "truncated": '{"version": 1, "meetings": [{"meeting_id": "m1", "sub',
        "empty": "", "collection": '{"meetings": {"a": 1}}', "row": json.dumps({"meetings": [good, "oops"]}),
    }
    for name, body in bad_files.items():
        state = tmp_path / f"{name}.json"
        state.write_text(body, encoding="utf-8")
        with pytest.raises(ValueError, match=str(state)):
            module.Port(None, None, None, None, state_path=state)
        assert state.read_text(encoding="utf-8") == body, name


def test_rename_meeting_persists_title_and_updates_digest(tmp_path):
    Port = _port_type()
    state = tmp_path / "meetings.json"
    port = Port(None, None, None, None, state_path=state)
    port._rows["m1"] = {
        "meeting_id": "m1",
        "subject": "owner",
        "status": "ready",
        "title": "Old Title",
        "digest": {"title": "Old Title"},
        "artifacts": {},
        "spans": [],
    }
    with port._lock:
        port._save_locked()

    res = port.rename_meeting("m1", "owner", "New Strategic Title")
    assert res["title"] == "New Strategic Title"
    assert port._rows["m1"]["title"] == "New Strategic Title"
    assert port._rows["m1"]["digest"]["title"] == "New Strategic Title"

    # Verify persisted to disk
    restored = Port(None, None, None, None, state_path=state)
    meeting = restored.meeting("m1", "owner")
    assert meeting["title"] == "New Strategic Title"
    assert meeting["digest"]["title"] == "New Strategic Title"


def test_flush_puts_the_pending_meeting_document(tmp_path, monkeypatch):
    module = _port_module()
    written = []

    class _Seed:
        @staticmethod
        def save_remote_state(payload, env=None, key=None, run=None):
            written.append(payload)
            return True

    monkeypatch.setattr(module, "_seed_module", lambda: _Seed)
    port = module.Port(None, None, None, None, state_path=tmp_path / "meetings.json")
    port._remote_storage_enabled = True
    port._rows["m1"] = {
        "meeting_id": "m1",
        "subject": "person@example.test",
        "status": "failed",
        "updated_at": "2026-10-28T00:00:02Z",
        "failure_message": "stopped",
        "spans": [],
    }
    with port._lock:
        port._save_locked()
    port.flush_storage()
    assert written[-1]["meetings"][0]["status"] == "failed"


def test_a_lost_s3_race_remerges_and_puts_the_ledger_again(tmp_path, monkeypatch):
    module = _port_module()
    attempts = []

    class _Seed:
        @staticmethod
        def save_remote_state(payload, env=None, key=None, run=None):
            attempts.append(payload)
            return len(attempts) > 1

        @staticmethod
        def read_state_or_seed(env=None, run=None):
            return {"version": 1, "meetings": []}, "state/meetings.json"

        @staticmethod
        def deleted_ids(document):
            return set()

        @staticmethod
        def merge_rows(stored, local, deleted):
            return local

    monkeypatch.setattr(module, "_seed_module", lambda: _Seed)
    port = module.Port(None, None, None, None, state_path=tmp_path / "meetings.json")
    port._remote_storage_enabled = True
    port._rows["m1"] = {
        "meeting_id": "m1",
        "subject": "person@example.test",
        "status": "failed",
        "updated_at": "2026-10-28T00:00:02Z",
        "failure_message": "stopped",
        "spans": [],
    }
    with port._lock:
        port._save_locked()
    port.flush_storage()
    assert len(attempts) == 2
    assert attempts[-1]["meetings"][0]["meeting_id"] == "m1"


def test_meeting_adopts_a_newer_remote_row_and_keeps_a_newer_local_one(tmp_path, monkeypatch):
    module = _port_module()
    remote = {
        "meetings": [
            {
                "meeting_id": "m1",
                "subject": "person@example.test",
                "status": "needs_review",
                "updated_at": "2026-10-28T00:00:05Z",
                "spans": [],
            }
        ]
    }

    real = module._seed_module()

    class _Seed:
        adopt = staticmethod(real.adopt)
        deleted_ids = staticmethod(real.deleted_ids)
        merge_rows = staticmethod(real.merge_rows)

        @staticmethod
        def read_state_or_seed(env=None, run=None):
            return remote, "state/meetings.json"

    monkeypatch.setattr(module, "_seed_module", lambda: _Seed)
    port = module.Port(None, None, None, None, state_path=tmp_path / "meetings.json")
    port._remote_storage_enabled = True
    port._rows["m1"] = {
        "meeting_id": "m1",
        "subject": "person@example.test",
        "status": "queued",
        "updated_at": "2026-10-28T00:00:01Z",
        "spans": [],
    }
    assert port.meeting("m1", "person@example.test")["status"] == "needs_review"
    port._rows["m1"]["status"] = "working"
    port._rows["m1"]["updated_at"] = "2026-10-28T00:00:09Z"
    assert port.meeting("m1", "person@example.test")["status"] == "working"

