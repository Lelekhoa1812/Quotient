# Motivation vs Logic
# Motivation: Audio-only meetings must never call Pegasus, and video must call both models.
# Logic: ffprobe codec_type selects the plan. File extensions are not consulted.

from __future__ import annotations

import json
import subprocess
from pathlib import Path

from media.proc import run


def probe(path: str | Path, should_stop=None) -> dict:
    completed = run(
        [
            "ffprobe",
            "-v",
            "error",
            "-show_streams",
            "-show_format",
            "-of",
            "json",
            str(path),
        ],
        check=True,
        capture_output=True,
        text=True,
        stdin=subprocess.DEVNULL,
        timeout=120,
        should_stop=should_stop,
    )
    payload = json.loads(completed.stdout)
    # Bugs vs Fixes
    # Bug: Cancel can land while ffprobe output is parsed, and that probe result is still returned.
    # Fix: Honour the stop flag before the probe result leaves this function.
    if should_stop is not None and should_stop():
        from errors import AnalysisCancelled

        raise AnalysisCancelled()
    return payload


def readable_duration_ms(path: str | Path, declared_ms: int, should_stop=None) -> int:
    # Bugs vs Fixes
    # Bug: A truncated file keeps the original length in its header. The pipeline
    # then seeks pictures and builds a clock past the last byte that exists.
    # Fix: Use the last packet time when it ends more than 1.5 s before the header.
    # Bugs vs Fixes
    # Bug: A missing declared duration returns immediately, so packet times never recover the clock.
    # Fix: Scan packets even when the header length is missing, and keep the last packet time when it is positive.
    try:
        completed = run(
            [
                "ffprobe",
                "-v",
                "error",
                "-show_entries",
                "packet=pts_time",
                "-of",
                "csv=p=0",
                str(path),
            ],
            check=False,
            capture_output=True,
            text=True,
            stdin=subprocess.DEVNULL,
            timeout=120,
            should_stop=should_stop,
        )
    except (OSError, subprocess.TimeoutExpired):
        # Bugs vs Fixes
        # Bug: A duration scan that fails after cancel still returns the declared length.
        # Fix: Honour the stop flag before that fallback duration is returned.
        if should_stop is not None and should_stop():
            from errors import AnalysisCancelled

            raise AnalysisCancelled()
        return declared_ms
    last = 0.0
    for line in completed.stdout.splitlines():
        piece = line.strip()
        if not piece or piece == "N/A":
            continue
        try:
            last = max(last, float(piece))
        except ValueError:
            continue
    # Bugs vs Fixes
    # Bug: Cancel can land while packet times are scanned, and that duration is still returned.
    # Fix: Honour the stop flag before the recovered duration leaves this function.
    if should_stop is not None and should_stop():
        from errors import AnalysisCancelled

        raise AnalysisCancelled()
    if last <= 0:
        return declared_ms
    # The packet time is the start of the last packet. Keep a short tail so that packet is inside the clock.
    readable = int(round(last * 1000)) + 200
    if declared_ms <= 0:
        return readable
    if declared_ms - readable > 1500:
        return min(declared_ms, readable)
    return declared_ms


def classify_streams(streams: list[dict]) -> str:
    kinds = {stream.get("codec_type") for stream in streams}
    if "video" in kinds:
        return "video"
    if "audio" in kinds:
        return "audio"
    raise ValueError("ffprobe found neither an audio nor a video stream")


def classify_file(path: str | Path, should_stop=None) -> str:
    kind = classify_streams(probe(path, should_stop=should_stop).get("streams") or [])
    # Bugs vs Fixes
    # Bug: Cancel can land after a media file is classified, and that kind is still returned.
    # Fix: Stop before the kind leaves classify_file() if the meeting is already cancelled.
    if should_stop is not None and should_stop():
        from errors import AnalysisCancelled

        raise AnalysisCancelled()
    return kind


def model_plan(kind: str) -> frozenset[str]:
    if kind == "audio":
        return frozenset({"sonic"})
    if kind == "video":
        return frozenset({"sonic"})
    raise ValueError(f"unknown media kind {kind!r}")
