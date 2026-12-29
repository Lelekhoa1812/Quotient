import json
import subprocess

import pytest

from media import diarize, storage


def test_recorder_media_types_with_codec_parameters_are_accepted_and_signed_without_them():
    assert storage.media_type_allowed("video/webm;codecs=vp8,opus")
    assert storage.media_type_allowed(" Audio/MP4 ; codecs=mp4a ")
    assert storage.base_media_type("video/webm;codecs=vp8,opus") == "video/webm"
    assert not storage.media_type_allowed("application/pdf") and not storage.media_type_allowed(None)


class _FakeProcess:
    """Stands in for the diarizer: writes its turns file when started, then reports it finished."""

    returncode = 0
    pid = 0

    def __init__(self, command, payload):
        with open(command[-1], "w", encoding="utf-8") as handle:
            handle.write(payload)

    def wait(self, timeout=None):
        return 0


def _run_with_output(monkeypatch, payload):
    monkeypatch.setenv("HF_TOKEN", "x")
    monkeypatch.setattr(diarize, "_python", lambda: "/bin/true")
    monkeypatch.setattr(diarize.subprocess, "Popen", lambda command, **kwargs: _FakeProcess(command, payload))
    return diarize.diarize_pcm(b"\x00\x00" * 16000)


def test_diarizer_output_that_is_not_an_object_or_has_bad_rows_never_crashes(monkeypatch):
    assert _run_with_output(monkeypatch, "[]") is None
    assert _run_with_output(monkeypatch, json.dumps({"turns": "x"})) is None
    rows = [[0, 1000, "spk_0"], ["x", 5, "spk_0"], [0, 0, "spk_1"], [-5, 10, "spk_1"], [10, 20]]
    assert _run_with_output(monkeypatch, json.dumps({"turns": rows})) == [(0, 1000, "spk_0")]


def test_a_diarizer_read_still_honours_cancel(monkeypatch):
    from pathlib import Path

    from errors import AnalysisCancelled

    stop = {"on": False}
    original = Path.read_text

    def read_and_stop(self, *args, **kwargs):
        text = original(self, *args, **kwargs)
        if self.name == "turns.json":
            stop["on"] = True
        return text

    monkeypatch.setattr(Path, "read_text", read_and_stop)
    monkeypatch.setenv("HF_TOKEN", "x")
    monkeypatch.setattr(diarize, "_python", lambda: "/bin/true")
    monkeypatch.setattr(
        diarize.subprocess,
        "Popen",
        lambda command, **kwargs: _FakeProcess(command, json.dumps({"turns": [[0, 1000, "spk_0"]]})),
    )
    with pytest.raises(AnalysisCancelled):
        diarize.diarize_pcm(b"\x00\x00" * 16000, should_stop=lambda: stop["on"])


def test_a_cancelled_diarizer_is_not_treated_as_missing_speakers(tmp_path, monkeypatch):
    import time

    from errors import AnalysisCancelled

    fake = tmp_path / "python"
    fake.write_text("#!/bin/sh\nsleep 60\n")
    fake.chmod(0o755)
    monkeypatch.setenv("HF_TOKEN", "x")
    monkeypatch.setattr(diarize, "_python", lambda: str(fake))
    started = time.monotonic()
    with pytest.raises(AnalysisCancelled):
        diarize.diarize_pcm(b"\x00\x00" * 16000, timeout_s=120, should_stop=lambda: True)
    assert time.monotonic() - started < 20


def test_a_cancelled_diarizer_does_not_wait_out_the_poll(tmp_path, monkeypatch):
    import time

    from errors import AnalysisCancelled

    fake = tmp_path / "python"
    fake.write_text("#!/bin/sh\nsleep 60\n")
    fake.chmod(0o755)
    monkeypatch.setenv("HF_TOKEN", "x")
    monkeypatch.setattr(diarize, "_python", lambda: str(fake))
    started = time.monotonic()
    with pytest.raises(AnalysisCancelled):
        diarize.diarize_pcm(b"\x00\x00" * 16000, timeout_s=120, should_stop=lambda: True)
    assert time.monotonic() - started < 0.5


def test_a_cancelled_meeting_stops_the_diarizer_and_everything_it_started(tmp_path, monkeypatch):
    import os
    import time

    marker = tmp_path / "pids"
    fake = tmp_path / "python"
    fake.write_text(f"#!/bin/sh\nsleep 60 &\necho $! > {marker}\nsleep 60\n")
    fake.chmod(0o755)
    monkeypatch.setenv("HF_TOKEN", "x")
    monkeypatch.setattr(diarize, "_python", lambda: str(fake))
    started = time.monotonic()
    from errors import AnalysisCancelled

    with pytest.raises(AnalysisCancelled):
        diarize.diarize_pcm(b"\x00\x00" * 16000, timeout_s=120, should_stop=marker.is_file)
    assert time.monotonic() - started < 20  # it did not run to the end of its 60 seconds
    time.sleep(0.3)
    with pytest.raises(ProcessLookupError):
        os.kill(int(marker.read_text()), 0)  # the background child went with it


def test_a_diarizer_that_outlives_its_time_limit_is_killed(tmp_path, monkeypatch):
    fake = tmp_path / "python"
    fake.write_text("#!/bin/sh\nsleep 60\n")
    fake.chmod(0o755)
    monkeypatch.setenv("HF_TOKEN", "x")
    monkeypatch.setattr(diarize, "_python", lambda: str(fake))
    assert diarize.diarize_pcm(b"\x00\x00" * 16000, timeout_s=1.5) is None
