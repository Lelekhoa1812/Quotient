import subprocess
from pathlib import Path

from media.probe import probe, readable_duration_ms
from visual.frames import extract_frame


def _clip(path: Path, seconds: int) -> None:
    subprocess.run(
        [
            "ffmpeg", "-v", "error", "-y",
            "-f", "lavfi", "-i", f"testsrc=size=320x240:rate=10:duration={seconds}",
            "-f", "lavfi", "-i", f"sine=frequency=440:duration={seconds}",
            "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac",
            "-movflags", "+faststart", "-shortest", str(path),
        ],
        check=True,
        capture_output=True,
        stdin=subprocess.DEVNULL,
        timeout=60,
    )


def test_a_complete_file_keeps_the_header_duration(tmp_path):
    path = tmp_path / "whole.mp4"
    _clip(path, 3)
    declared = int(round(float(probe(path)["format"]["duration"]) * 1000))
    assert abs(readable_duration_ms(path, declared) - declared) <= 1500


def test_a_missing_header_duration_uses_the_stream_clock(tmp_path):
    from loop.ingest import _duration_ms

    path = tmp_path / "clip.mp4"
    _clip(path, 3)
    info = probe(path)
    info["format"].pop("duration", None)
    declared = _duration_ms(info)
    assert abs(declared - 3000) <= 1500


def test_a_file_with_no_declared_duration_still_reads_packet_times(tmp_path):
    path = tmp_path / "clip.mp4"
    _clip(path, 3)
    recovered = readable_duration_ms(path, 0)
    assert recovered > 0
    assert abs(recovered - 3000) <= 1500


def test_a_truncated_file_stops_at_the_last_packet(tmp_path):
    full = tmp_path / "full.mp4"
    _clip(full, 8)
    cut = tmp_path / "cut.mp4"
    data = full.read_bytes()
    cut.write_bytes(data[: max(4096, len(data) // 3)])
    declared = int(round(float(probe(cut)["format"]["duration"]) * 1000))
    readable = readable_duration_ms(cut, declared)
    assert declared > 5000
    assert 0 < readable < declared - 1500


def test_extract_frame_writes_a_jpeg(tmp_path):
    path = tmp_path / "clip.mp4"
    _clip(path, 2)
    dest = tmp_path / "frame.jpg"
    extract_frame(path, 400, dest)
    assert dest.stat().st_size > 100


def test_a_duration_scan_still_honours_cancel(monkeypatch):
    import pytest
    from errors import AnalysisCancelled
    from media import probe as probe_mod

    stop = {"on": False}

    def fake_run(*_args, **_kwargs):
        stop["on"] = True
        return type("Completed", (), {"stdout": "0.0\n0.8\n", "returncode": 0, "stderr": ""})()

    monkeypatch.setattr(probe_mod, "run", fake_run)
    with pytest.raises(AnalysisCancelled):
        readable_duration_ms("x.mp4", 1000, should_stop=lambda: stop["on"])


def test_a_probe_read_still_honours_cancel(monkeypatch):
    import pytest
    from errors import AnalysisCancelled
    from media import probe as probe_mod

    stop = {"on": False}

    def fake_run(*_args, **_kwargs):
        stop["on"] = True
        return type("Completed", (), {"stdout": '{"streams":[{"codec_type":"audio"}],"format":{"duration":"1.0"}}', "returncode": 0, "stderr": ""})()

    monkeypatch.setattr(probe_mod, "run", fake_run)
    with pytest.raises(AnalysisCancelled):
        probe("x.mp4", should_stop=lambda: stop["on"])


def test_a_classified_file_still_honours_cancel(monkeypatch):
    import pytest
    from errors import AnalysisCancelled
    from media import probe as probe_mod
    from media.probe import classify_file

    stop = {"on": False}

    def probe_and_stop(path, should_stop=None):
        del path, should_stop
        stop["on"] = True
        return {"streams": [{"codec_type": "audio"}]}

    monkeypatch.setattr(probe_mod, "probe", probe_and_stop)
    with pytest.raises(AnalysisCancelled):
        classify_file("x.wav", should_stop=lambda: stop["on"])


def test_a_cancelled_probe_is_not_waited_out(tmp_path, monkeypatch):
    import os
    import threading
    import time

    from errors import AnalysisCancelled

    fake = tmp_path / "ffprobe"
    fake.write_text("#!/bin/sh\necho started > \"$(dirname \"$0\")/started\"\nsleep 60\n")
    fake.chmod(0o755)
    monkeypatch.setenv("PATH", f"{tmp_path}{os.pathsep}{os.environ.get('PATH', '')}")
    source = tmp_path / "clip.mp4"
    source.write_bytes(b"ftyp")
    stop = {"on": False}
    outcome: dict = {}

    def run():
        try:
            probe(source, should_stop=lambda: stop["on"])
        except AnalysisCancelled as exc:
            outcome["exc"] = exc
        except Exception as exc:
            # Bugs vs Fixes
            # Bug: A full-suite flake left outcome empty, so the failure could not say whether cancel missed or another error escaped.
            # Fix: Record any non-cancel exception so the next failure names the actual path.
            outcome["other"] = exc

    worker = threading.Thread(target=run)
    worker.start()
    # Bugs vs Fixes
    # Bug: A fixed 0.3s sleep can cancel before the fake ffprobe has started under full-suite load, so join(5) expires with an empty outcome.
    # Fix: Wait until the fake process writes its started marker, then cancel.
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline and not (tmp_path / "started").exists():
        time.sleep(0.02)
    assert (tmp_path / "started").exists()
    started = time.monotonic()
    stop["on"] = True
    worker.join(5)
    # Bugs vs Fixes
    # Bug: join(5) can return while the probe thread is still running, and the empty outcome hid that.
    # Fix: Fail if the thread is still alive or if a non-cancel exception escaped.
    assert not worker.is_alive()
    assert "other" not in outcome
    assert isinstance(outcome.get("exc"), AnalysisCancelled)
    assert time.monotonic() - started < 5


def test_a_frame_extract_still_honours_cancel(tmp_path, monkeypatch):
    import pytest
    from errors import AnalysisCancelled
    from media import proc as proc_mod

    dest = tmp_path / "frame.jpg"
    stop = {"on": False}

    def fake_run(*_args, **_kwargs):
        dest.write_bytes(b"jpeg")
        stop["on"] = True
        return type("Completed", (), {"returncode": 0, "stdout": b"", "stderr": b""})()

    monkeypatch.setattr(proc_mod, "run", fake_run)
    with pytest.raises(AnalysisCancelled):
        extract_frame(tmp_path / "clip.mp4", 400, dest, should_stop=lambda: stop["on"])


def test_a_cancelled_frame_extract_is_not_waited_out(tmp_path, monkeypatch):
    import os
    import threading
    import time

    from errors import AnalysisCancelled

    fake = tmp_path / "ffmpeg"
    fake.write_text("#!/bin/sh\necho started > \"$(dirname \"$0\")/started\"\nsleep 60\n")
    fake.chmod(0o755)
    monkeypatch.setenv("PATH", f"{tmp_path}{os.pathsep}{os.environ.get('PATH', '')}")
    source = tmp_path / "clip.mp4"
    source.write_bytes(b"ftyp")
    dest = tmp_path / "frame.jpg"
    stop = {"on": False}
    outcome: dict = {}

    def run():
        try:
            extract_frame(source, 400, dest, should_stop=lambda: stop["on"])
        except AnalysisCancelled as exc:
            outcome["exc"] = exc
        except Exception as exc:
            # Bugs vs Fixes
            # Bug: The sibling frame-cancel test has the same empty-outcome blind spot as the probe flake.
            # Fix: Record any non-cancel exception so a later failure names the actual path.
            outcome["other"] = exc

    worker = threading.Thread(target=run)
    worker.start()
    # Bugs vs Fixes
    # Bug: A fixed 0.3s sleep can cancel before the fake ffmpeg has started under full-suite load.
    # Fix: Wait until the fake process writes its started marker, then cancel.
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline and not (tmp_path / "started").exists():
        time.sleep(0.02)
    assert (tmp_path / "started").exists()
    started = time.monotonic()
    stop["on"] = True
    worker.join(5)
    # Bugs vs Fixes
    # Bug: join(5) can return while the frame thread is still running, and the empty outcome hid that.
    # Fix: Fail if the thread is still alive or if a non-cancel exception escaped.
    assert not worker.is_alive()
    assert "other" not in outcome
    assert isinstance(outcome.get("exc"), AnalysisCancelled)
    assert time.monotonic() - started < 5
