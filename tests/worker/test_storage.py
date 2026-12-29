import pytest

from media import storage


def test_upload_keys_are_minted_under_the_task_and_cannot_escape_it():
    assert storage.upload_key("task123", "Q3 review (final).mp4") == "uploads/task123/Q3-review-final.mp4"
    key = storage.upload_key("t/../x", "../../etc/passwd")
    assert key.startswith("uploads/tx/") and ".." not in key and key.count("/") == 2
    assert storage.upload_key("t", "") == "uploads/t/recording"


def test_only_audio_and_video_types_may_be_uploaded():
    assert storage.media_type_allowed("audio/mp4")
    assert storage.media_type_allowed("video/quicktime")
    assert not storage.media_type_allowed("application/pdf")  # a recording is audio or video; a PDF is a transcript (upload_allowed)
    assert not storage.media_type_allowed("text/html")
    assert not storage.media_type_allowed(None)


def test_local_upload_target_does_not_sign_aws_when_there_is_no_s3_endpoint(tmp_path, monkeypatch):
    from quotient.port import Port

    port = Port(None, None, None, None, state_path=tmp_path / "state.json")

    def boom(*_args, **_kwargs):
        raise AssertionError("aws presign")

    monkeypatch.setattr(storage, "presign_put", boom)
    monkeypatch.setenv("QUOTIENT_ENVIRONMENT", "local")
    monkeypatch.delenv("QUOTIENT_S3_ENDPOINT_URL", raising=False)
    target = port.upload_target("task1", "call.m4a", "audio/mp4", 1000)
    assert target["object_key"] == "uploads/task1/call.m4a"
    assert target["method"] == "PUT"
    assert target["upload_url"] == "http://127.0.0.1:8080/local/upload/task1/call.m4a"
    stored = tmp_path / "call.m4a"
    stored.write_bytes(b"audio")
    monkeypatch.setattr(storage, "local_upload_path", lambda key: stored if key == "uploads/task1/call.m4a" else None)
    assert port.uploaded_object("uploads/task1/call.m4a") == {"size": 5, "content_type": "audio/mp4"}


def test_port_refuses_non_media_and_oversize_uploads(tmp_path, monkeypatch):
    from quotient.port import Port

    port = Port(None, None, None, None, state_path=tmp_path / "state.json")
    monkeypatch.setattr(storage, "presign_put", lambda key, media_type: f"http://signed/{key}")
    target = port.upload_target("task1", "call.m4a", "audio/mp4", 1000)
    assert target == {
        "upload_url": "http://signed/uploads/task1/call.m4a",
        "method": "PUT",
        "headers": {"Content-Type": "audio/mp4"},
        "object_key": "uploads/task1/call.m4a",
    }
    with pytest.raises(Exception, match="audio or video"):
        port.upload_target("task1", "deck.pptx", "application/vnd.ms-powerpoint", 10)
    with pytest.raises(Exception, match="audio or video"):
        port.upload_target("task1", "movie.exe", "video-ish", 10)
    # A transcript is accepted by its extension, whatever generic type the browser sent.
    for name, kind in (("talk.srt", ""), ("talk.vtt", "text/vtt"), ("notes.md", "text/markdown"), ("m.pdf", "application/pdf"), ("m.docx", "application/octet-stream")):
        assert port.upload_target("task1", name, kind, 10)["object_key"] == f"uploads/task1/{name}"
    with pytest.raises(Exception, match="50 MB"):
        port.upload_target("task1", "huge.txt", "text/plain", storage.TRANSCRIPT_MAX_BYTES + 1)
    with pytest.raises(Exception, match="5 GB"):
        port.upload_target("task1", "huge.mp4", "video/mp4", storage.MAX_UPLOAD_BYTES + 1)


def test_a_stored_upload_over_the_cap_is_refused(tmp_path, monkeypatch):
    from quotient.port import Port

    port = Port(None, None, None, None, state_path=tmp_path / "state.json")
    monkeypatch.setattr(storage, "head", lambda key: {"size": storage.MAX_UPLOAD_BYTES + 1, "content_type": "video/mp4"})
    with pytest.raises(Exception, match="5 GB"):
        port.uploaded_object("uploads/task1/huge.mp4")
    monkeypatch.setattr(storage, "head", lambda key: {"size": storage.TRANSCRIPT_MAX_BYTES + 1, "content_type": "text/plain"})
    with pytest.raises(Exception, match="50 MB"):
        port.uploaded_object("uploads/task1/huge.txt")


def test_a_cancelled_download_stops_before_the_object_is_fully_copied(tmp_path, monkeypatch):
    import time

    from errors import AnalysisCancelled

    class Body:
        def __init__(self):
            self.reads = 0

        def read(self, n):
            self.reads += 1
            time.sleep(0.2)
            if self.reads > 20:
                return b""
            return b"x" * min(n, 1024)

    body = Body()

    class Client:
        def get_object(self, Bucket, Key):
            return {"Body": body}

    monkeypatch.setattr(storage, "_client", lambda: Client())
    monkeypatch.setattr(storage, "bucket_name", lambda: "bucket")
    stop = {"on": False}

    def should_stop():
        if body.reads >= 1:
            stop["on"] = True
        return stop["on"]

    started = time.monotonic()
    with pytest.raises(AnalysisCancelled):
        storage.download("uploads/t/a.mp4", tmp_path, should_stop=should_stop)
    assert body.reads < 8
    assert time.monotonic() - started < 2


def test_a_download_read_still_honours_cancel(tmp_path, monkeypatch):
    from errors import AnalysisCancelled

    class Body:
        def __init__(self):
            self.reads = 0

        def read(self, n):
            self.reads += 1
            if self.reads == 1:
                return b"abc"
            return b""

    body = Body()

    class Client:
        def get_object(self, Bucket, Key):
            return {"Body": body}

    monkeypatch.setattr(storage, "_client", lambda: Client())
    monkeypatch.setattr(storage, "bucket_name", lambda: "bucket")
    stop = {"on": False}

    def should_stop():
        if body.reads >= 2:
            stop["on"] = True
        return stop["on"]

    with pytest.raises(AnalysisCancelled):
        storage.download("uploads/t/a.mp4", tmp_path, should_stop=should_stop)
    assert list(tmp_path.iterdir()) == []


def test_a_storage_outage_is_not_reported_as_a_missing_recording(tmp_path, monkeypatch):
    class Missing(Exception):
        response = {"Error": {"Code": "NoSuchKey"}}

    class Outage(Exception):
        response = {"Error": {"Code": "InternalError"}}

    class Client:
        def __init__(self, exc):
            self.exc = exc

        def get_object(self, Bucket, Key):
            raise self.exc

    monkeypatch.setattr(storage, "bucket_name", lambda: "bucket")
    monkeypatch.setattr(storage, "_client", lambda: Client(Missing()))
    with pytest.raises(FileNotFoundError):
        storage.download("uploads/t/missing.mp4", tmp_path)
    monkeypatch.setattr(storage, "_client", lambda: Client(Outage()))
    with pytest.raises(storage.StorageUnavailable):
        storage.download("uploads/t/a.mp4", tmp_path)
