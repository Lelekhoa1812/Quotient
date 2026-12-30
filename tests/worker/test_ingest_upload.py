import time
from types import SimpleNamespace

import pytest

from errors import AnalysisCancelled, NotInvocable
from loop import ingest


@pytest.mark.parametrize(
    ("stderr", "expected"),
    [
        ("Your session has expired. Please reauthenticate using 'aws login'.", "AWS session expired"),
        ("An error occurred (AccessDenied) when calling PutObject", "lack permission"),
        ("opaque failure with account 123456789012", "check AWS credentials"),
    ],
)
def test_upload_failure_is_actionable_without_leaking_cli_output(monkeypatch, tmp_path, stderr, expected):
    monkeypatch.setattr(ingest.os, "environ", {"QUOTIENT_MEDIA_BUCKET": "test-bucket"})
    monkeypatch.setattr(
        ingest,
        "run_command",
        lambda *args, **kwargs: SimpleNamespace(returncode=1, stderr=stderr),
    )

    with pytest.raises(RuntimeError) as error:
        ingest._put_object(tmp_path / "slice.mp4", "derivatives/meeting-0.mp4")

    message = str(error.value)
    assert expected in message
    assert stderr not in message


def test_local_s3_endpoint_is_passed_to_aws_cli(monkeypatch, tmp_path):
    monkeypatch.setattr(
        ingest.os,
        "environ",
        {
            "QUOTIENT_MEDIA_BUCKET": "local-bucket",
            "QUOTIENT_S3_ENDPOINT_URL": "http://127.0.0.1:9000",
            "QUOTIENT_S3_ACCESS_KEY_ID": "minio-user",
            "QUOTIENT_S3_SECRET_ACCESS_KEY": "minio-secret",
        },
    )
    calls = []

    def fake_run(args, **kwargs):
        calls.append((args, kwargs))
        return SimpleNamespace(returncode=0, stderr="")

    monkeypatch.setattr(ingest, "run_command", fake_run)

    uri = ingest._put_object(tmp_path / "slice.mp4", "derivatives/meeting-0.mp4")

    assert uri == "s3://local-bucket/derivatives/meeting-0.mp4"
    args, kwargs = calls[0]
    assert args[args.index("--endpoint-url") + 1] == "http://127.0.0.1:9000"
    assert kwargs["env"]["AWS_ACCESS_KEY_ID"] == "minio-user"
    assert kwargs["env"]["AWS_SECRET_ACCESS_KEY"] == "minio-secret"


def test_a_cancelled_upload_is_not_waited_out(tmp_path, monkeypatch):
    import os
    import threading
    import time

    from errors import AnalysisCancelled

    fake = tmp_path / "aws"
    fake.write_text("#!/bin/sh\necho started > \"$(dirname \"$0\")/started\"\nsleep 60\n")
    fake.chmod(0o755)
    monkeypatch.setenv("PATH", f"{tmp_path}{os.pathsep}{os.environ.get('PATH', '')}")
    monkeypatch.setenv("QUOTIENT_MEDIA_BUCKET", "test-bucket")
    source = tmp_path / "slice.mp4"
    source.write_bytes(b"video")
    stop = {"on": False}
    outcome: dict = {}

    def run():
        try:
            ingest._put_object(source, "derivatives/meeting-0.mp4", should_stop=lambda: stop["on"])
        except AnalysisCancelled as exc:
            outcome["exc"] = exc
        except Exception as exc:
            outcome["other"] = exc

    worker = threading.Thread(target=run)
    worker.start()
    # Bugs vs Fixes
    # Bug: A fixed 0.3s sleep can cancel before the fake upload command has started under full-suite load.
    # Fix: Wait until the fake process writes its started marker, then cancel.
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline and not (tmp_path / "started").exists():
        time.sleep(0.02)
    assert (tmp_path / "started").exists()
    started = time.monotonic()
    stop["on"] = True
    worker.join(5)
    assert not worker.is_alive()
    assert "other" not in outcome
    assert isinstance(outcome.get("exc"), AnalysisCancelled)
    assert time.monotonic() - started < 5


def test_an_upload_still_honours_cancel(tmp_path, monkeypatch):
    from errors import AnalysisCancelled

    monkeypatch.setenv("QUOTIENT_ENVIRONMENT", "local")
    source = tmp_path / "slice.mp4"
    source.write_bytes(b"video")
    stop = {"on": False}

    def fake_run(*_args, **_kwargs):
        stop["on"] = True
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    monkeypatch.setattr(ingest, "run_command", fake_run)
    with pytest.raises(AnalysisCancelled):
        ingest._put_object(source, "derivatives/meeting-0.mp4", should_stop=lambda: stop["on"])


def test_a_cancelled_window_cut_is_not_waited_out(tmp_path, monkeypatch):
    import os
    import threading
    import time
    from types import SimpleNamespace

    from errors import AnalysisCancelled

    fake = tmp_path / "ffmpeg"
    fake.write_text("#!/bin/sh\necho started > \"$(dirname \"$0\")/started\"\nsleep 60\n")
    fake.chmod(0o755)
    monkeypatch.setenv("PATH", f"{tmp_path}{os.pathsep}{os.environ.get('PATH', '')}")
    source = tmp_path / "meeting.mp4"
    source.write_bytes(b"video")
    part = SimpleNamespace(index=0, source_start_ms=0, duration_ms=1000)
    stop = {"on": False}
    outcome: dict = {}

    def run():
        try:
            ingest._cut(source, part, should_stop=lambda: stop["on"])
        except AnalysisCancelled as exc:
            outcome["exc"] = exc
        except Exception as exc:
            outcome["other"] = exc

    worker = threading.Thread(target=run)
    worker.start()
    # Bugs vs Fixes
    # Bug: A fixed 0.3s sleep can cancel before the fake window cut has started under full-suite load.
    # Fix: Wait until the fake process writes its started marker, then cancel.
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline and not (tmp_path / "started").exists():
        time.sleep(0.02)
    assert (tmp_path / "started").exists()
    started = time.monotonic()
    stop["on"] = True
    worker.join(5)
    assert not worker.is_alive()
    assert "other" not in outcome
    assert isinstance(outcome.get("exc"), AnalysisCancelled)
    assert time.monotonic() - started < 5


def test_a_window_cut_still_honours_cancel(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from errors import AnalysisCancelled

    source = tmp_path / "meeting.mp4"
    source.write_bytes(b"video")
    part = SimpleNamespace(index=0, source_start_ms=0, duration_ms=1000)
    dest = tmp_path / "meeting-0.mp4"
    stop = {"on": False}

    def fake_run(*_args, **_kwargs):
        dest.write_bytes(b"cut")
        stop["on"] = True
        return SimpleNamespace(returncode=0, stdout=b"", stderr=b"")

    monkeypatch.setattr(ingest, "run_command", fake_run)
    with pytest.raises(AnalysisCancelled):
        ingest._cut(source, part, should_stop=lambda: stop["on"])
    assert not dest.exists()


def test_local_s3_upload_rejects_partial_credentials(monkeypatch, tmp_path):
    monkeypatch.setattr(
        ingest.os,
        "environ",
        {
            "QUOTIENT_MEDIA_BUCKET": "local-bucket",
            "QUOTIENT_S3_ENDPOINT_URL": "http://127.0.0.1:9000",
            "QUOTIENT_S3_ACCESS_KEY_ID": "minio-user",
        },
    )

    with pytest.raises(RuntimeError, match="both access and secret keys"):
        ingest._put_object(tmp_path / "slice.mp4", "derivatives/meeting-0.mp4")


def test_nonlocal_upload_requires_explicit_bucket(monkeypatch, tmp_path):
    monkeypatch.setattr(ingest.os, "environ", {"QUOTIENT_ENVIRONMENT": "production"})
    with pytest.raises(RuntimeError, match="QUOTIENT_MEDIA_BUCKET must be configured"):
        ingest._put_object(tmp_path / "slice.mp4", "derivatives/meeting-0.mp4")


def test_local_s3_video_ingest_records_skipped_visual_analysis(monkeypatch, tmp_path):
    source = tmp_path / "meeting.mp4"
    source.write_bytes(b"video")
    temporary_dirs = []
    monkeypatch.setenv("QUOTIENT_S3_ENDPOINT_URL", "http://127.0.0.1:9000")
    monkeypatch.setattr(ingest, "probe", lambda _path, **_kwargs: {"format": {"duration": "1"}})
    monkeypatch.setattr(ingest, "classify_file", lambda _path, **_kwargs: "video")

    def write_pcm(_source, dest, **_kwargs):
        temporary_dirs.append(dest.parent)
        dest.write_bytes(b"\0" * 32000)

    monkeypatch.setattr(ingest, "write_pcm", write_pcm)
    monkeypatch.setattr(ingest, "_silence_ranges", lambda *_args, **_kwargs: [])
    monkeypatch.setattr(ingest, "_put_object", lambda *_args, **_kwargs: "s3://local/meeting.mp4")
    monkeypatch.setattr(ingest, "Registry", lambda: object())
    monkeypatch.setattr(ingest, "Transport", lambda: object())

    class FakeSonic:
        def __init__(self, *_args):
            pass

        def transcribe(self, *_args, **_kwargs):
            return [], []

    class FakeFish:
        def transcribe(self, *_args, **_kwargs):
            return [], []

    monkeypatch.setattr("sonic.fish.FishClient", FakeFish)

    class FakeFrames:
        def __init__(self, *_args, **_kwargs):
            pass

        def read_frames(self, *_args, **_kwargs):
            return [], 8000, 0

    monkeypatch.setattr("visual.frames.FrameReader", FakeFrames)

    stages = []
    ledger = ingest.assemble(source, "local-meeting", progress_callback=stages.append)

    assert ledger.observations == []
    assert len(ledger.notes) == 1
    assert "Visual analysis was skipped" in ledger.notes[0].statement
    assert stages == ["Streaming audio transcription and reading the picture from video frames"]
    assert temporary_dirs and not temporary_dirs[0].exists()


def test_a_video_meeting_does_not_call_pegasus(monkeypatch, tmp_path):
    source = tmp_path / "meeting.mp4"
    source.write_bytes(b"video")
    monkeypatch.delenv("QUOTIENT_S3_ENDPOINT_URL", raising=False)
    monkeypatch.setenv("QUOTIENT_PEGASUS_BUCKET", "axion-meeting-dev-pegasus")
    monkeypatch.setattr(ingest, "probe", lambda _path, **_kwargs: {"format": {"duration": "1"}})
    monkeypatch.setattr(ingest, "classify_file", lambda _path, **_kwargs: "video")

    def write_pcm(_source, dest, **_kwargs):
        dest.write_bytes(b"\0" * 32000)

    monkeypatch.setattr(ingest, "write_pcm", write_pcm)
    monkeypatch.setattr(ingest, "_silence_ranges", lambda *_args, **_kwargs: [])
    monkeypatch.setattr(ingest, "_put_object", lambda *_args, **_kwargs: "s3://local/meeting.mp4")
    monkeypatch.setattr(ingest, "Registry", lambda: object())
    monkeypatch.setattr(ingest, "Transport", lambda: object())

    class FakeSonic:
        def __init__(self, *_args):
            self.should_stop = None
            self.refresh_credentials = None
            self.cache = None

        def transcribe(self, *_args, **_kwargs):
            return [], []

    class FakeFrames:
        def __init__(self, *_args, **_kwargs):
            pass

        def read_frames(self, *_args, **_kwargs):
            return [], 8000, 0

    class FakeFish:
        def transcribe(self, *_args, **_kwargs):
            return [], []

    monkeypatch.setattr("sonic.fish.FishClient", FakeFish)
    monkeypatch.setattr("visual.frames.FrameReader", FakeFrames)
    stages = []
    ledger = ingest.assemble(source, "no-pegasus-meeting", progress_callback=stages.append, model_provider="nim", speech_provider="fish")
    assert any("Visual analysis was skipped" in note.statement for note in ledger.notes)
    assert stages == ["Streaming audio transcription and reading the picture from video frames"]


@pytest.mark.parametrize("local_s3", [False, True])
def test_a_skipped_picture_event_scan_does_not_store_an_aws_bedrock_note(monkeypatch, tmp_path, local_s3):
    source = tmp_path / "meeting.mp4"
    source.write_bytes(b"video")
    if local_s3:
        monkeypatch.setenv("QUOTIENT_S3_ENDPOINT_URL", "http://127.0.0.1:9000")
        monkeypatch.delenv("QUOTIENT_PEGASUS_BUCKET", raising=False)
    else:
        monkeypatch.delenv("QUOTIENT_S3_ENDPOINT_URL", raising=False)
        monkeypatch.setenv("QUOTIENT_PEGASUS_BUCKET", "axion-meeting-dev-pegasus")
    monkeypatch.setattr(ingest, "probe", lambda _path, **_kwargs: {"format": {"duration": "1"}})
    monkeypatch.setattr(ingest, "classify_file", lambda _path, **_kwargs: "video")

    def write_pcm(_source, dest, **_kwargs):
        dest.write_bytes(b"\0" * 32000)

    monkeypatch.setattr(ingest, "write_pcm", write_pcm)
    monkeypatch.setattr(ingest, "_silence_ranges", lambda *_args, **_kwargs: [])
    monkeypatch.setattr(ingest, "_put_object", lambda *_args, **_kwargs: "s3://local/meeting.mp4")
    monkeypatch.setattr(ingest, "Registry", lambda: object())
    monkeypatch.setattr(ingest, "Transport", lambda: object())

    class FakeFrames:
        def __init__(self, *_args, **_kwargs):
            pass

        def read_frames(self, *_args, **_kwargs):
            return [], 8000, 0

    class FakeFish:
        def transcribe(self, *_args, **_kwargs):
            return [], []

    monkeypatch.setattr("sonic.fish.FishClient", FakeFish)
    monkeypatch.setattr("visual.frames.FrameReader", FakeFrames)
    ledger = ingest.assemble(source, "skip-note-meeting", model_provider="nim", speech_provider="fish")
    statements = " ".join(note.statement for note in ledger.notes)
    assert "Visual analysis was skipped" in statements
    assert "frames" in statements
    assert "AWS" not in statements
    assert "Bedrock" not in statements
    assert "Pegasus" not in statements


def test_pegasus_parts_go_to_the_aws_bucket_when_media_is_on_minio(monkeypatch, tmp_path):
    # A live Pegasus scan is no longer started, even when a Pegasus bucket is set.
    source = tmp_path / "meeting.mp4"
    source.write_bytes(b"video")
    monkeypatch.setenv("QUOTIENT_S3_ENDPOINT_URL", "http://127.0.0.1:9000")
    monkeypatch.setenv("QUOTIENT_PEGASUS_BUCKET", "axion-meeting-dev-pegasus")
    monkeypatch.setattr(ingest, "probe", lambda _path, **_kwargs: {"format": {"duration": "1"}})
    monkeypatch.setattr(ingest, "classify_file", lambda _path, **_kwargs: "video")

    def write_pcm(_source, dest, **_kwargs):
        dest.write_bytes(b"\0" * 32000)

    monkeypatch.setattr(ingest, "write_pcm", write_pcm)
    monkeypatch.setattr(ingest, "_silence_ranges", lambda *_args, **_kwargs: [])
    monkeypatch.setattr(ingest, "_put_object", lambda *_args, **_kwargs: "s3://local/meeting.mp4")
    monkeypatch.setattr(ingest, "Registry", lambda: object())
    monkeypatch.setattr(ingest, "Transport", lambda: object())

    class FakeSonic:
        def __init__(self, *_args):
            pass

        def transcribe(self, *_args, **_kwargs):
            return [], []

    class FakeFrames:
        def __init__(self, *_args, **_kwargs):
            pass

        def read_frames(self, *_args, **_kwargs):
            return [], 8000, 0

    class FakeFish:
        def transcribe(self, *_args, **_kwargs):
            return [], []

    monkeypatch.setattr("sonic.fish.FishClient", FakeFish)
    monkeypatch.setattr("visual.frames.FrameReader", FakeFrames)
    stages = []
    ledger = ingest.assemble(source, "aws-pegasus-meeting", progress_callback=stages.append, speech_provider="fish")

    assert any("skipped" in note.statement.lower() for note in ledger.notes)
    assert stages == ["Streaming audio transcription and reading the picture from video frames"]


def test_aws_bucket_upload_drops_the_minio_endpoint_and_credentials(monkeypatch, tmp_path):
    seen = {}

    def fake_run(command, **kwargs):
        seen["command"] = command
        seen["env"] = kwargs.get("env")
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    monkeypatch.setattr(
        ingest.os,
        "environ",
        {
            "QUOTIENT_S3_ENDPOINT_URL": "http://127.0.0.1:9000",
            "QUOTIENT_S3_ACCESS_KEY_ID": "minio-user",
            "QUOTIENT_S3_SECRET_ACCESS_KEY": "minio-secret",
        },
    )
    monkeypatch.setattr(ingest, "run_command", fake_run)
    uri = ingest._put_object(tmp_path / "part.mp4", "derivatives/m-0.mp4", aws_bucket="axion-meeting-dev-pegasus")

    assert uri == "s3://axion-meeting-dev-pegasus/derivatives/m-0.mp4"
    assert "--endpoint-url" not in seen["command"]
    assert seen["env"] is None


def _prepare_cached_assemble(monkeypatch, tmp_path, *, kind: str):
    source = tmp_path / ("meeting.mp4" if kind == "video" else "meeting.wav")
    source.write_bytes(b"media")
    pcm = b"\0" * 32000
    monkeypatch.setenv("QUOTIENT_ENVIRONMENT", "local")
    monkeypatch.setenv("QUOTIENT_TRANSCRIPT_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.delenv("QUOTIENT_S3_ENDPOINT_URL", raising=False)
    monkeypatch.setattr(ingest, "probe", lambda _path, **_kwargs: {"format": {"duration": "1"}})
    monkeypatch.setattr(ingest, "classify_file", lambda _path, **_kwargs: kind)

    stop = {"on": False}

    def write_pcm(_source, dest, **_kwargs):
        dest.write_bytes(pcm)

    monkeypatch.setattr(ingest, "write_pcm", write_pcm)
    monkeypatch.setattr(ingest, "_silence_ranges", lambda *_args, **_kwargs: [])
    monkeypatch.setattr(ingest, "_put_object", lambda *_args, **_kwargs: "s3://local/meeting.mp4")
    monkeypatch.setattr(ingest, "Registry", lambda: object())
    monkeypatch.setattr(ingest, "Transport", lambda: object())

    class FakeSonic:
        def __init__(self, *_args):
            self.should_stop = None

        def transcribe(self, *_args, **_kwargs):
            return [], []

    class FakeFish:
        def __init__(self, *_args, **_kwargs):
            self.should_stop = None

        def transcribe(self, *_args, **_kwargs):
            return [], []

    monkeypatch.setattr("sonic.fish.FishClient", FakeFish)
    monkeypatch.setattr("media.diarize.diarize_pcm", lambda *_args, **_kwargs: (_ for _ in ()).throw(AssertionError("fresh diarization")))
    return source, pcm, stop


@pytest.mark.parametrize("stage", ["diarization", "pegasus", "frames"])
def test_a_cached_ingest_stage_still_honours_cancel(monkeypatch, tmp_path, stage):
    from errors import AnalysisCancelled
    from media.artifacts import ArtifactCache
    from visual.frames import FRAME_INTERVAL_MS, MAX_FRAMES

    kind = "audio" if stage == "diarization" else "video"
    source, pcm, stop = _prepare_cached_assemble(monkeypatch, tmp_path, kind=kind)
    original_get = ArtifactCache.get

    def get_and_stop(self, should_stop=None):
        value = original_get(self, should_stop=should_stop)
        stop["on"] = True
        return value

    monkeypatch.setattr(ArtifactCache, "get", get_and_stop)
    if stage == "diarization":
        ArtifactCache.for_audio("gap51", "diarization", pcm, ingest.DIARIZER_VERSION).put([[0, 1000, "spk_0"]])
    elif stage == "pegasus":
        ArtifactCache.for_audio("gap51", "pegasus", pcm, ingest.SCAN_VERSION, ingest.PEGASUS_WINDOW_MS).put(
            ingest._scan_payload([], [], [], [])
        )
        ArtifactCache.for_audio("gap51", "diarization", pcm, ingest.DIARIZER_VERSION).put([[0, 1000, "spk_0"]])
        ArtifactCache.for_audio("gap51", "frames", pcm, ingest.FRAME_VERSION, FRAME_INTERVAL_MS, MAX_FRAMES).put(
            {"readings": [], "interval": FRAME_INTERVAL_MS}
        )
    else:
        ArtifactCache.for_audio("gap51", "pegasus", pcm, ingest.SCAN_VERSION, ingest.PEGASUS_WINDOW_MS).put(
            ingest._scan_payload([], [], [], [])
        )
        ArtifactCache.for_audio("gap51", "diarization", pcm, ingest.DIARIZER_VERSION).put([[0, 1000, "spk_0"]])
        ArtifactCache.for_audio("gap51", "frames", pcm, ingest.FRAME_VERSION, FRAME_INTERVAL_MS, MAX_FRAMES).put(
            {"readings": [], "interval": FRAME_INTERVAL_MS}
        )

    with pytest.raises(AnalysisCancelled):
        ingest.assemble(
            source,
            "gap51-meeting",
            should_stop=lambda: stop["on"],
            cache_scope="gap51",
            speech_provider="fish",
        )


def test_assemble_still_honours_cancel_after_parallel_stages(monkeypatch, tmp_path):
    from errors import AnalysisCancelled

    source, _pcm, stop = _prepare_cached_assemble(monkeypatch, tmp_path, kind="audio")
    monkeypatch.setattr("media.diarize.diarize_pcm", lambda *_args, **_kwargs: [(0, 1000, "spk_0")])

    class FakeFish:
        def transcribe(self, *_args, **_kwargs):
            stop["on"] = True
            return [], []

    monkeypatch.setattr("sonic.fish.FishClient", FakeFish)
    with pytest.raises(AnalysisCancelled):
        ingest.assemble(
            source,
            "gap55-meeting",
            should_stop=lambda: stop["on"],
            speech_provider="fish",
        )


def test_assemble_still_honours_cancel_after_pcm_read(monkeypatch, tmp_path):
    from pathlib import Path

    from errors import AnalysisCancelled

    source, _pcm, stop = _prepare_cached_assemble(monkeypatch, tmp_path, kind="audio")
    original = Path.read_bytes

    def read_and_stop(self):
        data = original(self)
        if self.name == "audio.pcm":
            stop["on"] = True
        return data

    monkeypatch.setattr(Path, "read_bytes", read_and_stop)
    progress = []
    with pytest.raises(AnalysisCancelled):
        ingest.assemble(
            source,
            "gap80-meeting",
            should_stop=lambda: stop["on"],
            speech_provider="fish",
            progress_callback=progress.append,
        )
    assert progress == []


@pytest.mark.parametrize("stage", ["diarization", "frames"])
def test_a_cancelled_ingest_stage_does_not_write_the_cache(monkeypatch, tmp_path, stage):
    from types import SimpleNamespace

    from errors import AnalysisCancelled
    from media.artifacts import ArtifactCache
    from visual.frames import FRAME_INTERVAL_MS, MAX_FRAMES

    kind = "audio" if stage == "diarization" else "video"
    source, pcm, stop = _prepare_cached_assemble(monkeypatch, tmp_path, kind=kind)
    if stage != "diarization":
        monkeypatch.setenv("QUOTIENT_PEGASUS_BUCKET", "pegasus-bucket")

    def diarize_and_stop(*_args, **_kwargs):
        if stage == "diarization":
            stop["on"] = True
        return [(0, 1000, "spk_0")]

    monkeypatch.setattr("media.diarize.diarize_pcm", diarize_and_stop)

    class FakeReader:
        def __init__(self, *_args, **_kwargs):
            pass

        def read_frames(self, *_args, **_kwargs):
            if stage == "frames":
                stop["on"] = True
            return [], FRAME_INTERVAL_MS, 0

    monkeypatch.setattr("visual.frames.FrameReader", FakeReader)

    with pytest.raises(AnalysisCancelled):
        ingest.assemble(
            source,
            "gap63-meeting",
            should_stop=lambda: stop["on"],
            cache_scope="gap63",
            speech_provider="fish",
        )

    if stage == "diarization":
        cache = ArtifactCache.for_audio("gap63", "diarization", pcm, ingest.DIARIZER_VERSION)
    elif stage == "pegasus":
        cache = ArtifactCache.for_audio("gap63", "pegasus", pcm, ingest.SCAN_VERSION, ingest.PEGASUS_WINDOW_MS)
    else:
        cache = ArtifactCache.for_audio("gap63", "frames", pcm, ingest.FRAME_VERSION, FRAME_INTERVAL_MS, MAX_FRAMES)
    assert cache.path is not None and not cache.path.is_file()


def test_a_nim_video_meeting_reads_frames_on_nim_and_skips_pegasus(monkeypatch, tmp_path):
    source = tmp_path / "meeting.mp4"
    source.write_bytes(b"video")
    monkeypatch.delenv("QUOTIENT_S3_ENDPOINT_URL", raising=False)
    monkeypatch.setenv("QUOTIENT_PEGASUS_BUCKET", "axion-meeting-dev-pegasus")
    monkeypatch.setattr(ingest, "probe", lambda _path, **_kwargs: {"format": {"duration": "1"}})
    monkeypatch.setattr(ingest, "classify_file", lambda _path, **_kwargs: "video")

    def write_pcm(_source, dest, **_kwargs):
        dest.write_bytes(b"\0" * 32000)

    monkeypatch.setattr(ingest, "write_pcm", write_pcm)
    monkeypatch.setattr(ingest, "_silence_ranges", lambda *_args, **_kwargs: [])
    monkeypatch.setattr(ingest, "_put_object", lambda *_args, **_kwargs: "s3://local/meeting.mp4")
    monkeypatch.setattr(ingest, "Registry", lambda: object())
    monkeypatch.setattr(ingest, "Transport", lambda: object())

    class FakeFish:
        def transcribe(self, *_args, **_kwargs):
            return [], []

    monkeypatch.setattr("sonic.fish.FishClient", FakeFish)
    seen = {}

    class FakeNim:
        pass

    monkeypatch.setattr("bedrock.provider.transport_for", lambda name: FakeNim() if name == "nim" else (_ for _ in ()).throw(AssertionError(name)))
    monkeypatch.setattr("bedrock.nim.available", lambda: True)

    class FakeFrames:
        def __init__(self, _registry, transport, **kwargs):
            seen["transport"] = type(transport).__name__
            seen["model"] = kwargs.get("model")
            seen["region"] = kwargs.get("region")

        def read_frames(self, *_args, **_kwargs):
            return [], 8000, 0

    monkeypatch.setattr("visual.frames.FrameReader", FakeFrames)
    ledger = ingest.assemble(source, "nim-video", speech_provider="fish", model_provider="nim")
    assert seen["transport"] == "FakeNim"


def test_nim_frame_reading_does_not_fall_back_to_a_text_only_model(monkeypatch, tmp_path):
    source = tmp_path / "meeting.mp4"
    source.write_bytes(b"video")
    monkeypatch.delenv("QUOTIENT_S3_ENDPOINT_URL", raising=False)
    monkeypatch.setattr(ingest, "probe", lambda _path, **_kwargs: {"format": {"duration": "1"}})
    monkeypatch.setattr(ingest, "classify_file", lambda _path, **_kwargs: "video")
    monkeypatch.setattr(ingest, "write_pcm", lambda _source, dest, **_kwargs: dest.write_bytes(b"\0" * 32000))
    monkeypatch.setattr(ingest, "_silence_ranges", lambda *_args, **_kwargs: [])
    monkeypatch.setattr(ingest, "Registry", lambda: object())
    monkeypatch.setattr(ingest, "Transport", lambda: object())
    monkeypatch.setattr("media.diarize.diarize_pcm", lambda *_args, **_kwargs: [])

    class FakeFish:
        def transcribe(self, *_args, **_kwargs):
            return [], []

    monkeypatch.setattr("sonic.fish.FishClient", FakeFish)
    monkeypatch.setattr("bedrock.provider.transport_for", lambda name: object())
    seen = {}

    class FakeFrames:
        def __init__(self, _registry, transport, **kwargs):
            seen["model"] = kwargs.get("model")
            seen["fallback"] = kwargs.get("fallback")

        def read_frames(self, *_args, **_kwargs):
            return [], 8000, 0

    monkeypatch.setattr("visual.frames.FrameReader", FakeFrames)
    ingest.assemble(source, "nim-vision-fallback", speech_provider="fish", model_provider="nim")
    assert seen["model"] == "nvidia/nemotron-3.5-super-vl-120b-a12b"
    assert seen["fallback"] != "poolside/laguna-xs-2.1"
    assert seen["fallback"] != "z-ai/glm-5.3-flash"
    assert seen["fallback"] in {None, "nvidia/nemotron-3-nano-omni-30b-a3b-reasoning"}


def test_a_local_nim_meeting_names_the_frames_the_gateway_read_and_keeps_naming_them_on_a_replay(monkeypatch, tmp_path):
    source = tmp_path / "meeting.mp4"
    source.write_bytes(b"video")
    monkeypatch.delenv("QUOTIENT_S3_ENDPOINT_URL", raising=False)
    monkeypatch.setenv("QUOTIENT_ENVIRONMENT", "local")
    monkeypatch.setenv("FREE_ROUTER_LOCAL_API_KEY", "sk-fr-test")
    monkeypatch.setenv("QUOTIENT_TRANSCRIPT_CACHE_DIR", str(tmp_path))
    monkeypatch.setattr(ingest, "probe", lambda _path, **_kwargs: {"format": {"duration": "1"}})
    monkeypatch.setattr(ingest, "classify_file", lambda _path, **_kwargs: "video")
    monkeypatch.setattr(ingest, "write_pcm", lambda _source, dest, **_kwargs: dest.write_bytes(b"\0" * 32000))
    monkeypatch.setattr(ingest, "_silence_ranges", lambda *_args, **_kwargs: [])
    monkeypatch.setattr(ingest, "Registry", lambda: object())
    monkeypatch.setattr(ingest, "Transport", lambda: object())
    monkeypatch.setattr("media.diarize.diarize_pcm", lambda *_args, **_kwargs: [])

    class FakeFish:
        def transcribe(self, *_args, **_kwargs):
            return [], []

    monkeypatch.setattr("sonic.fish.FishClient", FakeFish)
    monkeypatch.setattr("bedrock.provider.transport_for", lambda name: object())
    seen = {"reads": 0}

    class FakeFrames:
        def __init__(self, _registry, transport, **kwargs):
            self.transport = transport
            seen["transport"] = type(transport).__name__
            seen["fallback"] = kwargs.get("fallback")

        def read_frames(self, *_args, **_kwargs):
            seen["reads"] += 1
            self.transport.served = 2
            return [], 8000, 0

    monkeypatch.setattr("visual.frames.FrameReader", FakeFrames)
    expected = "2 video frames were read by the local FreeRouter gateway because NVIDIA NIM did not answer."
    for _ in range(2):
        ledger = ingest.assemble(source, "nim-gateway", speech_provider="fish", model_provider="nim", cache_scope="gateway-test")
        assert expected in [note.statement for note in ledger.notes]
    assert seen == {"reads": 1, "transport": "FrameFallback", "fallback": None}

    class RejectedFrames(FakeFrames):
        def read_frames(self, *_args, **_kwargs):
            self.transport.served = 7  # answered, but none passed validation
            return [], 8000, 7

    monkeypatch.setattr("visual.frames.FrameReader", RejectedFrames)
    ledger = ingest.assemble(source, "nim-rejected", speech_provider="fish", model_provider="nim", cache_scope="rejected-test")
    statements = [note.statement for note in ledger.notes]
    assert any(statement.startswith("7 video frames could not be read") for statement in statements)
    assert not any("were read by" in statement for statement in statements)


def test_openrouter_frame_reading_falls_back_to_particle(monkeypatch, tmp_path):
    source = tmp_path / "meeting.mp4"
    source.write_bytes(b"video")
    monkeypatch.delenv("QUOTIENT_S3_ENDPOINT_URL", raising=False)
    monkeypatch.setattr(ingest, "probe", lambda _path, **_kwargs: {"format": {"duration": "1"}})
    monkeypatch.setattr(ingest, "classify_file", lambda _path, **_kwargs: "video")
    monkeypatch.setattr(ingest, "write_pcm", lambda _source, dest, **_kwargs: dest.write_bytes(b"\0" * 32000))
    monkeypatch.setattr(ingest, "_silence_ranges", lambda *_args, **_kwargs: [])
    monkeypatch.setattr(ingest, "Registry", lambda: object())
    monkeypatch.setattr(ingest, "Transport", lambda: object())
    monkeypatch.setattr("media.diarize.diarize_pcm", lambda *_args, **_kwargs: [])

    class FakeFish:
        def transcribe(self, *_args, **_kwargs):
            return [], []

    monkeypatch.setattr("sonic.fish.FishClient", FakeFish)
    monkeypatch.setattr("bedrock.provider.transport_for", lambda name: object())
    seen = {}

    class FakeFrames:
        def __init__(self, _registry, transport, **kwargs):
            seen["model"] = kwargs.get("model")
            seen["fallback"] = kwargs.get("fallback")

        def read_frames(self, *_args, **_kwargs):
            return [], 8000, 0

    monkeypatch.setattr("visual.frames.FrameReader", FakeFrames)
    ingest.assemble(source, "openrouter-vision-fallback", speech_provider="fish", model_provider="openrouter")
    assert seen["model"] == "nvidia/nemotron-3.5-super-vl:free"
    assert seen["fallback"] == "particle-ai/particle-1:free"


def test_a_video_assemble_does_not_upload_when_the_picture_event_scan_is_not_started(monkeypatch, tmp_path):
    source = tmp_path / "meeting.mp4"
    source.write_bytes(b"video")
    monkeypatch.delenv("QUOTIENT_S3_ENDPOINT_URL", raising=False)
    monkeypatch.setattr(ingest, "probe", lambda _path, **_kwargs: {"format": {"duration": "1"}})
    monkeypatch.setattr(ingest, "classify_file", lambda _path, **_kwargs: "video")
    monkeypatch.setattr(ingest, "write_pcm", lambda _source, dest, **_kwargs: dest.write_bytes(b"\0" * 32000))
    monkeypatch.setattr(ingest, "_silence_ranges", lambda *_args, **_kwargs: [])
    monkeypatch.setattr(ingest, "Registry", lambda: object())
    monkeypatch.setattr(ingest, "Transport", lambda: object())
    monkeypatch.setattr("media.diarize.diarize_pcm", lambda *_args, **_kwargs: [])

    def boom(*_args, **_kwargs):
        raise RuntimeError("S3 upload failed: AWS session expired; reauthenticate with `aws login`")

    monkeypatch.setattr(ingest, "_put_object", boom)

    class FakeFish:
        def transcribe(self, *_args, **_kwargs):
            return [], []

    class FakeFrames:
        def __init__(self, *_args, **_kwargs):
            pass

        def read_frames(self, *_args, **_kwargs):
            return [], 8000, 0

    monkeypatch.setattr("sonic.fish.FishClient", FakeFish)
    monkeypatch.setattr("visual.frames.FrameReader", FakeFrames)
    ledger = ingest.assemble(source, "no-upload-meeting", model_provider="nim", speech_provider="fish")
    assert any("Visual analysis was skipped" in note.statement for note in ledger.notes)


def test_assemble_does_not_call_sonic(monkeypatch, tmp_path):
    from errors import NotInvocable

    source = tmp_path / "meeting.wav"
    source.write_bytes(b"audio")
    monkeypatch.setattr(ingest, "probe", lambda _path, **_kwargs: {"format": {"duration": "1"}})
    monkeypatch.setattr(ingest, "classify_file", lambda _path, **_kwargs: "audio")
    monkeypatch.setattr(ingest, "write_pcm", lambda _source, dest, **_kwargs: dest.write_bytes(b"\0" * 32000))
    monkeypatch.setattr(ingest, "_silence_ranges", lambda *_args, **_kwargs: [])
    monkeypatch.setattr(ingest, "Registry", lambda: object())
    monkeypatch.setattr(ingest, "Transport", lambda: object())
    monkeypatch.setattr(ingest, "SonicClient", lambda *_args, **_kwargs: (_ for _ in ()).throw(AssertionError("SonicClient")))
    monkeypatch.setattr("media.diarize.diarize_pcm", lambda *_args, **_kwargs: [])
    with pytest.raises(NotInvocable, match="sonic-unavailable"):
        ingest.assemble(source, "no-sonic-meeting", speech_provider="sonic")


def test_a_failed_transcription_stops_the_frame_reader(monkeypatch, tmp_path):
    source = tmp_path / "meeting.mp4"
    source.write_bytes(b"video")
    monkeypatch.delenv("QUOTIENT_S3_ENDPOINT_URL", raising=False)
    monkeypatch.setattr(ingest, "probe", lambda _path, **_kwargs: {"format": {"duration": "1"}})
    monkeypatch.setattr(ingest, "classify_file", lambda _path, **_kwargs: "video")
    monkeypatch.setattr(ingest, "write_pcm", lambda _source, dest, **_kwargs: dest.write_bytes(b"\0" * 32000))
    monkeypatch.setattr(ingest, "_silence_ranges", lambda *_args, **_kwargs: [])
    monkeypatch.setattr(ingest, "Registry", lambda: object())
    monkeypatch.setattr(ingest, "Transport", lambda: object())
    monkeypatch.setattr("media.diarize.diarize_pcm", lambda *_args, **_kwargs: [])
    monkeypatch.setattr("bedrock.provider.transport_for", lambda name: object())
    seen = {"stopped": False}

    class FailingFish:
        def transcribe(self, *_args, **_kwargs):
            raise NotInvocable("transcribe-2-pro", "fish-exhausted: HTTP 400")

    class SlowFrames:
        def __init__(self, *_args, **_kwargs):
            pass

        def read_frames(self, _path, _duration, should_stop=None):
            until = time.monotonic() + 5
            while time.monotonic() < until:
                if should_stop():
                    seen["stopped"] = True
                    raise AnalysisCancelled()
                time.sleep(0.01)
            return [], 8000, 0

    monkeypatch.setattr("sonic.fish.FishClient", FailingFish)
    monkeypatch.setattr("visual.frames.FrameReader", SlowFrames)
    with pytest.raises(NotInvocable):
        ingest.assemble(source, "speech-fails", speech_provider="fish", model_provider="nim")
    assert seen["stopped"]

