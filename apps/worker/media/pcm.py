# Motivation vs Logic
# Motivation: Nova 2.5 Sonic consumes 16 kHz mono 16-bit PCM while the source clock stays put.
# Logic: ffmpeg resamples without -ss or atrim. Sample index 0 is source time 0.

from __future__ import annotations

import os
import subprocess
from pathlib import Path

SAMPLE_RATE = 16000
SAMPLE_WIDTH = 2


def ffmpeg_pcm_args(src: str | Path, dest: str | Path) -> list[str]:
    return [
        "ffmpeg",
        "-y",
        "-i",
        str(src),
        "-ac",
        "1",
        "-ar",
        str(SAMPLE_RATE),
        "-f",
        "s16le",
        "-acodec",
        "pcm_s16le",
        str(dest),
    ]


def write_pcm(src: str | Path, dest: str | Path, should_stop=None) -> int:
    # Bugs vs Fixes
    # Bug: ffmpeg inherited the terminal. A background API process group
    # received SIGTTIN and stayed stopped, so the PCM stage never finished.
    # Fix: Detach stdin. The source path is an argument, not a pipe.
    from media.proc import run

    try:
        run(
            ffmpeg_pcm_args(src, dest),
            check=True,
            capture_output=True,
            stdin=subprocess.DEVNULL,
            timeout=int(os.environ.get("QUOTIENT_MEDIA_TIMEOUT_SECONDS", "3600")),
            should_stop=should_stop,
        )
    except subprocess.CalledProcessError as error:
        # A video with only a picture makes ffmpeg write nothing; say so instead of "unreadable".
        stderr = (error.stderr or b"")
        text = stderr.decode("utf-8", "replace") if isinstance(stderr, bytes) else str(stderr)
        if "does not contain any stream" in text or "matches no streams" in text:
            from errors import NoAudioTrack

            raise NoAudioTrack("the recording has no audio stream") from None
        raise
    data = Path(dest).read_bytes()
    if len(data) % SAMPLE_WIDTH:
        raise ValueError("PCM byte length is not a whole number of 16-bit samples")
    # Bugs vs Fixes
    # Bug: Cancel can land while the PCM file is read back, and that sample count is still returned.
    # Fix: Honour the stop flag before the PCM length leaves this function.
    if should_stop is not None and should_stop():
        from errors import AnalysisCancelled

        raise AnalysisCancelled()
    return len(data) // SAMPLE_WIDTH
