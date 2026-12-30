# Motivation vs Logic
# Motivation: submit_meeting has an object key and no transcript. The worker has to
# build the ledger from that file before the publish gate can run.
# Logic: Resolve the key under derivatives/, transcribe the slice PCM, read
# sampled frames for the picture, then return a Ledger. The full source
# file is never opened.

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import threading
from pathlib import Path

from bedrock.wire import Transport, invalidate_iam
from errors import AnalysisCancelled, NotInvocable
from graph.span import Span
from loop.pool import map_ordered
from loop.quality import Ledger
from bedrock.limits import PEGASUS_WINDOW_MS
from media.artifacts import ArtifactCache
from media.clock import build_table
from media.compact import IndexedSpan
from media.pcm import write_pcm
from media.probe import classify_file, probe, readable_duration_ms
from media.proc import run as run_command
from pegasus.client import Observation, Screen, Sighting, VisualNote
from registry.load import Registry
from sonic.client import SonicClient

_BUCKET = "axion-meeting-local"
# Change either of these when the prompt, schema or settings behind a cached artefact change.
SCAN_VERSION = "scan-3"
FRAME_VERSION = "frames-2"
DIARIZER_VERSION = "pyannote-3.1-t0.5-m12"


def repo_root() -> Path:
    return Path(__file__).resolve().parents[3]


# Motivation vs Logic
# Motivation: ffmpeg and aws calls had no timeout, so a hung process left a meeting "working"
# forever and held its thread. Logic: Generous fixed ceilings (a long recording legitimately
# takes minutes); a timeout raises and the meeting fails with a plain message.
MEDIA_TIMEOUT_SECONDS = int(os.environ.get("QUOTIENT_MEDIA_TIMEOUT_SECONDS", "3600"))
UPLOAD_TIMEOUT_SECONDS = int(os.environ.get("QUOTIENT_UPLOAD_TIMEOUT_SECONDS", "1800"))


def _transcript_cache(scope: str | None, pcm: bytes, registry, context: str | None):
    """Per-owner, per-audio cache of finished transcription segments. Off unless local or configured."""
    from bedrock.limits import SONIC_HANDOFF_SAMPLES, SONIC_MODEL
    from registry.ids import SONIC
    from sonic.cache import TranscriptCache, cache_key

    directory = os.environ.get("QUOTIENT_TRANSCRIPT_CACHE_DIR", "").strip()
    if directory.lower() == "off" or not hasattr(registry, "prompt"):
        return None
    if not directory:
        if os.environ.get("QUOTIENT_ENVIRONMENT", "").strip().lower() == "local":
            directory = str(repo_root() / ".local" / "run" / "transcripts")
        elif scope:
            directory = str(Path(tempfile.gettempdir()) / "quotient" / "transcripts")
        else:
            return None
    version = getattr(registry.prompt(SONIC), "version", 1)
    primary_key = cache_key(
        scope or "", pcm, handoff=SONIC_HANDOFF_SAMPLES, model=SONIC_MODEL, version=version, context=context
    )
    fallback_keys = [
        cache_key(
            fb_scope, pcm, handoff=SONIC_HANDOFF_SAMPLES, model=SONIC_MODEL, version=version, context=context
        )
        for fb_scope in ("local-dev", "portal", "", "staging")
        if fb_scope != (scope or "")
    ]
    return TranscriptCache(Path(directory), primary_key, fallback_keys=tuple(fallback_keys))


def resolve_object(object_key: str) -> Path:
    root = repo_root()
    derivatives = (root / "derivatives").resolve()
    candidate = (root / object_key).resolve()
    if candidate != derivatives and derivatives not in candidate.parents:
        raise FileNotFoundError("object key is outside derivatives")
    if not candidate.is_file():
        raise FileNotFoundError("media object is not on disk")
    return candidate


def open_source(object_key: str, should_stop=None) -> tuple[Path, Path | None]:
    # Bugs vs Fixes
    # Bug: A seeded meeting keeps object_key derivatives/<file>. The analysis
    # process has no derivatives tree, so a reindex raises FileNotFoundError and
    # the earlier analysis is restored.
    # Fix: Read a derivatives file from local disk when it is there. Otherwise
    # copy that key from MinIO or AWS object storage into a temporary directory.
    from media.storage import MAX_UPLOAD_BYTES, TRANSCRIPT_MAX_BYTES, download, is_transcript_upload

    # Bugs vs Fixes
    # Bug: An upload PUT does not bind Content-Length, and this copy had no
    # ceiling, so a declared size under the cap could still land a larger object.
    # Fix: Stop the copy at the recording or transcript limit already used when
    # the upload URL is issued.
    name = object_key.rsplit("/", 1)[-1]
    limit = TRANSCRIPT_MAX_BYTES if is_transcript_upload(name) else MAX_UPLOAD_BYTES

    if object_key.startswith("uploads/"):
        # Bugs vs Fixes
        # Bug: A local upload lived on disk, but assemble always downloaded it from AWS.
        # Fix: Read the local upload file when there is no S3 endpoint.
        from media.storage import local_disk_mode, local_upload_path

        if local_disk_mode():
            local = local_upload_path(object_key)
            if local is not None and local.is_file():
                return local, None
        path = download(object_key, max_bytes=limit, should_stop=should_stop)
        return path, path.parent
    try:
        return resolve_object(object_key), None
    except FileNotFoundError as exc:
        if "outside derivatives" in str(exc):
            raise
        path = download(object_key, max_bytes=limit, should_stop=should_stop)
        return path, path.parent


def assemble(
    path: Path,
    meeting_id: str,
    *,
    context: str | None = None,
    progress_callback=None,
    should_stop=None,
    cache_scope: str | None = None,
    speech_provider: str | None = None,
    model_provider: str | None = None,
) -> Ledger:
    # The extracted PCM is large and contains the full spoken meeting. Keep it
    # outside derivatives and remove it after success or any failed stage.
    with tempfile.TemporaryDirectory(prefix="quotient-audio-") as temporary:
        return _assemble(
            path,
            meeting_id,
            pcm_path=Path(temporary) / "audio.pcm",
            context=context,
            progress_callback=progress_callback,
            should_stop=should_stop,
            cache_scope=cache_scope,
            speech_provider=speech_provider,
            model_provider=model_provider,
        )


def _assemble(
    path: Path,
    meeting_id: str,
    *,
    pcm_path: Path,
    context: str | None = None,
    progress_callback=None,
    should_stop=None,
    cache_scope: str | None = None,
    speech_provider: str | None = None,
    model_provider: str | None = None,
) -> Ledger:
    info = probe(path, should_stop=should_stop)
    kind = classify_file(path, should_stop=should_stop)
    declared_ms = _duration_ms(info)
    duration_ms = readable_duration_ms(path, declared_ms, should_stop=should_stop)
    # Bugs vs Fixes
    # Bug: A missing header duration fails the meeting even when stream clocks or packet times can recover it.
    # Fix: After stream and packet recovery, fail only when no positive duration remains.
    if duration_ms <= 0:
        raise RuntimeError("ffprobe did not report a duration")
    if duration_ms < declared_ms:
        _stage(f"duration readable {duration_ms} header {declared_ms}")
    # Bugs vs Fixes
    # Bug: Serial prepare leaves transcription waiting on PCM, silence, and upload, and a video meeting then waits on speech before frames.
    # Fix: Prepare the file on three threads, then run Fish or ElevenLabs, diarization, and frames together. A live Pegasus scan is not started.
    def prepare_pcm() -> None:
        _stage("pcm")
        write_pcm(path, pcm_path, should_stop=should_stop)

    def prepare_upload() -> str | None:
        if kind != "video":
            return None
        # Bugs vs Fixes
        # Bug: A video meeting still uploads the recording to AWS S3 for a live picture-event scan, so a local NIM+Fish run fails on AWS sign-in even though that scan is not started.
        # Fix: Skip the AWS upload. Keep a local MinIO playback copy when a local S3 endpoint is set. Frames still read the local file.
        if not os.environ.get("QUOTIENT_S3_ENDPOINT_URL", "").strip():
            return None
        _stage("upload")
        return _put_object(path, f"derivatives/{meeting_id}-0.mp4", should_stop=should_stop)

    prepared = map_ordered(lambda fn: fn(), (prepare_pcm, lambda: _silence_ranges(path, duration_ms, should_stop=should_stop), prepare_upload), should_stop=should_stop)
    silent = prepared[1]
    uploaded = prepared[2]
    pcm = pcm_path.read_bytes()
    # Bugs vs Fixes
    # Bug: Cancel can land while the PCM file is read back, and assemble still reports transcription progress.
    # Fix: Stop after that read if the meeting is already cancelled.
    if should_stop is not None and should_stop():
        raise AnalysisCancelled()
    speech, silence = _timeline_from(meeting_id, duration_ms, silent)
    registry = Registry()
    transport = Transport()
    table = build_table(duration_ms, [])
    pegasus_bucket = os.environ.get("QUOTIENT_PEGASUS_BUCKET", "").strip()
    local_endpoint = os.environ.get("QUOTIENT_S3_ENDPOINT_URL", "").strip()
    from bedrock.provider import default_provider, normalise_provider

    family = normalise_provider(model_provider) or default_provider()
    # Pegasus is an AWS Bedrock scan. Video meetings read the picture from frames instead.
    skip_pegasus = True
    if progress_callback:
        if kind == "video" and skip_pegasus:
            progress_callback("Streaming audio transcription and reading the picture from video frames")
        elif kind == "video":
            progress_callback("Transcribing audio and analyzing video in parallel")
        else:
            progress_callback("Streaming audio transcription")
    # Bugs vs Fixes
    # Bug: Prepare can finish after cancel, and cached ingest stages then return without looking at the stop flag.
    # Fix: Stop before the parallel ingest stages start.
    if should_stop is not None and should_stop():
        raise AnalysisCancelled()

    def run_sonic():
        from bedrock.provider import default_speech, normalise_speech

        chosen = normalise_speech(speech_provider) or default_speech()
        _stage(chosen)
        # Bugs vs Fixes
        # Bug: Assemble still constructed SonicClient when speech was sonic or the old default, which spends AWS credit.
        # Fix: Refuse Sonic. Fish Audio and ElevenLabs remain the transcription paths.
        if chosen == "sonic":
            raise NotInvocable("sonic", "sonic-unavailable")
        if chosen == "fish":
            from sonic.fish import FishClient

            client = FishClient()
            client.should_stop = should_stop
            return client.transcribe(pcm, meeting_id=meeting_id, speech_spans=speech, table=table, context=context)
        if chosen == "elevenlabs":
            from sonic.eleven import ElevenClient

            client = ElevenClient()
            client.should_stop = should_stop
            return client.transcribe(pcm, meeting_id=meeting_id, speech_spans=speech, table=table, context=context)
        client = SonicClient(registry, transport)
        client.should_stop = should_stop
        client.refresh_credentials = invalidate_iam
        client.cache = _transcript_cache(cache_scope, pcm, registry, context)
        return client.transcribe(
            pcm,
            meeting_id=meeting_id,
            speech_spans=speech,
            table=table,
            context=context,
        )

    # Bugs vs Fixes
    # Bug: A failed transcription was reported only after the frame reader finished, two hours later on a
    # 25-minute video, and every frame read in between was thrown away.
    # Fix: A failed transcription stops the frame reader.
    speech_failed = threading.Event()

    def transcribe():
        try:
            return run_sonic()
        except BaseException:
            speech_failed.set()
            raise

    def frames_should_stop() -> bool:
        return speech_failed.is_set() or (should_stop is not None and should_stop())

    def run_pegasus():
        # Bugs vs Fixes
        # Bug: A video meeting still sent the event scan to TwelveLabs Pegasus on Bedrock, which spends AWS credit.
        # Fix: Restore a saved scan when one exists. Otherwise skip the live scan. Frames still read the picture.
        cache = ArtifactCache.for_audio(cache_scope, "pegasus", pcm, SCAN_VERSION, PEGASUS_WINDOW_MS)
        hit = _restore_scan(cache.get(should_stop=should_stop))
        if hit is not None:
            # Bugs vs Fixes
            # Bug: A cached visual scan returns without looking at the stop flag, so a cancelled meeting still continues.
            # Fix: Honour cancel on the cache hit the same way a live scan does.
            if should_stop is not None and should_stop():
                raise AnalysisCancelled()
            _stage("pegasus_cached")
            return hit
        if local_endpoint and not pegasus_bucket:
            _stage("pegasus_skipped_local_s3")
        else:
            _stage("pegasus_skipped")
        # Bugs vs Fixes
        # Bug: A skipped picture-event scan stored a note that named AWS Bedrock, so a meeting with no screens published that sentence as the video transcript.
        # Fix: Keep the Visual analysis was skipped prefix for lens remap, and name frames without AWS, Bedrock, or Pegasus.
        note = VisualNote(
            id=f"{meeting_id}-note-scan-skipped",
            statement=(
                "Visual analysis was skipped because a live picture-event scan is not started; "
                "on-screen text and names are still read from frames."
            ),
        )
        return [], [note], [], []

    def run_diarization():
        _stage("diarization")
        from media.diarize import diarize_pcm

        # The diarizer numbers voices by first appearance on every run, and a name a person gave a voice is
        # keyed to that id, so a re-analysis replays the first run's turns to keep the ids the same.
        cache = ArtifactCache.for_audio(cache_scope, "diarization", pcm, DIARIZER_VERSION)
        saved = cache.get(should_stop=should_stop)
        if isinstance(saved, list):
            restored = [tuple(item) for item in saved if isinstance(item, list) and len(item) == 3]
            if restored:
                # Bugs vs Fixes
                # Bug: Cached diarizer turns return without looking at the stop flag, so a cancelled meeting still continues.
                # Fix: Honour cancel on the cache hit the same way a live diarization does.
                if should_stop is not None and should_stop():
                    raise AnalysisCancelled()
                _stage("diarization_cached")
                return restored
        found = diarize_pcm(pcm, should_stop=should_stop)
        # Bugs vs Fixes
        # Bug: Cancel can land after live diarization, and ingest still writes those turns into the cache.
        # Fix: Honour the stop flag before the turns are cached.
        if should_stop is not None and should_stop():
            raise AnalysisCancelled()
        if found:
            cache.put([list(item) for item in found])
        return found

    def gateway_note(served, reader: str = "") -> list:
        # The meeting records NIM, so frames another service read have to be named on it, on a replay too.
        if not served:
            return []
        frames = "1 video frame was" if served == 1 else f"{served} video frames were"
        return [VisualNote(id=f"{meeting_id}-note-frames-gateway", statement=f"{frames} read by {reader or 'the local FreeRouter gateway'} because NVIDIA NIM did not answer.")]

    def run_frames():
        # What is on screen and whose name is shown are read from sampled frames (see visual.frames), not
        # taken from the video model's free text, which invented placeholder names and table contents.
        from bedrock.reason import _MODELS
        from visual.frames import FRAME_INTERVAL_MS, MAX_FRAMES, FrameReader

        _stage("frames")
        cache = ArtifactCache.for_audio(cache_scope, "frames", pcm, FRAME_VERSION, FRAME_INTERVAL_MS, MAX_FRAMES)
        from visual.frames import merge_readings

        saved = cache.get(should_stop=should_stop)
        if isinstance(saved, dict) and isinstance(saved.get("readings"), list) and isinstance(saved.get("interval"), int):
            # Bugs vs Fixes
            # Bug: Cached frame readings return without looking at the stop flag, so a cancelled meeting still continues.
            # Fix: Honour cancel on the cache hit the same way a live frame scan does.
            if should_stop is not None and should_stop():
                raise AnalysisCancelled()
            _stage("frames_cached")
            screens, sightings = merge_readings(
                [(int(at), data) for at, data in saved["readings"]],
                saved["interval"],
                duration_ms,
                meeting_id,
                should_stop=should_stop,
            )
            return screens, sightings, gateway_note(saved.get("gateway_frames"), saved.get("gateway_name"))
        model, cap, fallback = _MODELS["llm"]
        from bedrock.limits import REASON_REGION

        frame_transport = transport
        frame_model, frame_fallback, frame_region, frame_cap = model, fallback, REASON_REGION, cap
        # Bugs vs Fixes
        # Bug: The ingest comment still called OpenRouter Super VL a free vision model after the latest vision probe returned HTTP 503 on every OpenRouter key.
        # Fix: Name that 503 result and the Particle frame fallback. Groq still reads frames on NIM.
        # NIM Super VL is the NIM and Groq picture model. OpenRouter Super VL vision is HTTP 503, so OpenRouter frames fall back to Particle.
        vision = family if family in {"nim", "openrouter"} else ("nim" if family != "bedrock" else "")
        if vision:
            from bedrock.provider import plans, transport_for

            planned = plans(vision)["slm"]
            frame_transport = transport_for(vision)
            from bedrock.provider import vision_fallback

            # Bugs vs Fixes
            # Bug: A busy Super VL fell back to the SLM text model Laguna, which rejects frame images and fails the meeting.
            # Fix: Keep the frame fallback on a vision model.
            frame_model, frame_fallback, frame_region, frame_cap = planned.model, vision_fallback(vision), planned.region, planned.max_output_tokens

        # Bugs vs Fixes
        # Bug: With every NIM picture model down, a video meeting fails even though a local free gateway can read the frames.
        # Fix: On a local NIM run with a gateway key, send frames NIM cannot read to it, and say so on the meeting.
        gateway_reader = None
        backup_name = ""
        if vision == "nim":
            from bedrock.gateway import FrameFallback, frame_backup

            backup = frame_backup()
            if backup is not None:
                gateway_reader = frame_transport = FrameFallback(frame_transport, backup[0])
                backup_name = backup[1]
                frame_fallback = None

        try:
            reader = FrameReader(registry, frame_transport, model=frame_model, fallback=frame_fallback, region=frame_region, cap=frame_cap)
            readings, interval, failed = reader.read_frames(path, duration_ms, should_stop=frames_should_stop)
        except AnalysisCancelled:
            # Bugs vs Fixes
            # Bug: A cancelled frame scan is treated as a missing picture, so the meeting keeps analysing after stop.
            # Fix: Let AnalysisCancelled leave the ingest path unchanged.
            raise
        except Exception as exc:  # reading the picture is an enrichment: the transcript must still complete
            from errors import NotInvocable
            from bedrock.chat import ChatUnavailable
            from bedrock.nim import NimUnavailable
            from bedrock.wire import BedrockUnavailable

            # Bugs vs Fixes
            # Bug: Missing vision-model access is treated as a missing picture, so the meeting keeps analysing.
            # A missing OpenRouter, NIM, or Bedrock key is also treated as a missing picture.
            # Fix: Let NotInvocable, ChatUnavailable, NimUnavailable, and BedrockUnavailable leave the ingest path unchanged.
            if isinstance(exc, (NotInvocable, ChatUnavailable, NimUnavailable, BedrockUnavailable)):
                raise
            print(f"frames skipped: {type(exc).__name__}", file=sys.stderr, flush=True)
            return [], [], [VisualNote(id=f"{meeting_id}-note-frames-unavailable", statement=f"On-screen text and names could not be read from the video ({type(exc).__name__}).")]
        screens, sightings = merge_readings(readings, interval, duration_ms, meeting_id, should_stop=should_stop)
        notes = []
        if failed:
            notes.append(VisualNote(id=f"{meeting_id}-note-frames-failed", statement=f"{failed} video frames could not be read, so on-screen text and names may be missing for those moments."))
        # Bugs vs Fixes
        # Bug: Cancel can land after a live frame scan, and ingest still writes those readings into the cache.
        # Fix: Honour the stop flag before the readings are cached.
        if should_stop is not None and should_stop():
            raise AnalysisCancelled()
        served = gateway_reader.served if gateway_reader is not None else 0
        # Bugs vs Fixes
        # Bug: A meeting said "7 frames could not be read" and "7 frames were read by AWS Bedrock": the backup reader
        # counts answers, and answers that failed validation are not readings.
        # Fix: With failures, never claim more backup frames than there are readings.
        if failed:
            served = min(served, len(readings))
        notes.extend(gateway_note(served, backup_name))
        if not failed:
            cache.put({"readings": [[at, data] for at, data in readings], "interval": interval, "gateway_frames": served, "gateway_name": backup_name})
        return screens, sightings, notes

    # Diarization runs beside transcription (seconds versus real-time streaming) and is optional.
    if kind == "video":
        spoken_pack, pegasus_pack, turns, frames_pack = map_ordered(lambda fn: fn(), (transcribe, run_pegasus, run_diarization, run_frames), should_stop=should_stop)
        spoken, _seams = spoken_pack
        observations, notes, _unused_screens, _unused_sightings = pegasus_pack
        screens, sightings, frame_notes = frames_pack
        notes = list(notes) + list(frame_notes)
    else:
        spoken_pack, turns = map_ordered(lambda fn: fn(), (run_sonic, run_diarization), should_stop=should_stop)
        spoken, _seams = spoken_pack
        observations = []
        notes = []
        screens = []
        sightings = []
    # Bugs vs Fixes
    # Bug: Parallel ingest stages can finish after cancel, and assemble still clamps and attaches speakers.
    # Fix: Honour the stop flag before that remaining CPU work.
    if should_stop is not None and should_stop():
        raise AnalysisCancelled()
    _clamp(spoken, duration_ms)
    from identity.resolve import resolve_visual
    from media.diarize import attach_speakers

    # Names the video shows are matched to the diarizer's voices before lines are attached, so two ids
    # that the picture shows are one person are one voice from the start.
    identities, merges = resolve_visual(turns or [], sightings) if turns and sightings else ([], [])
    if merges:
        gone = {other: keep for keep, other in merges}
        turns = [(start, end, gone.get(voice, voice)) for start, end, voice in turns]
    attach_speakers(spoken, turns)
    spans = list(spoken) + silence
    return Ledger(
        meeting_id=meeting_id,
        duration_ms=duration_ms,
        kind=kind,
        spans=spans,
        index=[
            IndexedSpan(
                id=span.id,
                kind=span.kind,
                start_ms=span.start_ms,
                end_ms=span.end_ms,
                overlap=bool(span.overlap),
            )
            for span in spans
        ],
        observations=observations,
        notes=notes,
        screens=screens,
        sightings=sightings,
        visual_identities=identities,
        visual_merges=merges,
        turns=list(turns or []),
    )


def _stage(name: str) -> None:
    print(f"analysis stage: {name}", file=sys.stderr, flush=True)


def _duration_ms(info: dict) -> int:
    # Bugs vs Fixes
    # Bug: The clock is taken only from format.duration, so a file whose streams still report a length is treated as unreadable.
    # Fix: Use the header duration when it is positive, otherwise the longest stream duration, otherwise 0 so packet times can recover it.
    raw = (info.get("format") or {}).get("duration")
    seconds = float(raw) if raw not in (None, "N/A", "") else 0.0
    if seconds <= 0:
        for stream in info.get("streams") or []:
            piece = stream.get("duration")
            if piece in (None, "N/A", ""):
                continue
            try:
                seconds = max(seconds, float(piece))
            except (TypeError, ValueError):
                continue
    if seconds <= 0:
        return 0
    return int(round(seconds * 1000))


def _timeline(path: Path, meeting_id: str, duration_ms: int) -> tuple[list[Span], list[Span]]:
    silent = _silence_ranges(path, duration_ms)
    return _timeline_from(meeting_id, duration_ms, silent)


def _timeline_from(meeting_id: str, duration_ms: int, silent: list[tuple[int, int]]) -> tuple[list[Span], list[Span]]:
    speech_ranges = _complement(silent, duration_ms)
    if not speech_ranges:
        speech_ranges = [(0, duration_ms)]
    speech = [
        Span(
            id=f"{meeting_id}-vad-{index}",
            meeting_id=meeting_id,
            kind="speech",
            start_ms=start,
            end_ms=end,
            raw_text="",
        )
        for index, (start, end) in enumerate(speech_ranges)
        if end > start
    ]
    silence = [
        Span(
            id=f"{meeting_id}-silence-{index}",
            meeting_id=meeting_id,
            kind="silence",
            start_ms=start,
            end_ms=end,
            raw_text="",
        )
        for index, (start, end) in enumerate(silent)
        if end > start
    ]
    return speech, silence


def _silence_ranges(path: Path, duration_ms: int, should_stop=None) -> list[tuple[int, int]]:
    completed = run_command(
        [
            "ffmpeg",
            "-hide_banner",
            "-i",
            str(path),
            "-af",
            "silencedetect=noise=-35dB:d=0.4",
            "-f",
            "null",
            "-",
        ],
        capture_output=True,
        text=True,
        stdin=subprocess.DEVNULL,
        timeout=MEDIA_TIMEOUT_SECONDS,
        should_stop=should_stop,
    )
    if completed.returncode != 0 and "silence_" not in (completed.stderr or ""):
        # A failed run used to read as "no silence found", so the whole file counted as speech.
        raise subprocess.CalledProcessError(completed.returncode, ["ffmpeg", "silencedetect"], stderr=completed.stderr)
    ranges: list[tuple[int, int]] = []
    start: int | None = None
    for line in (completed.stderr or "").splitlines():
        if "silence_start:" in line:
            start = _ms_field(line, "silence_start:")
        elif "silence_end:" in line and start is not None:
            end = _ms_field(line, "silence_end:")
            if end > start:
                ranges.append((max(0, start), min(duration_ms, end)))
            start = None
    if start is not None and duration_ms > start:
        ranges.append((start, duration_ms))
    # Bugs vs Fixes
    # Bug: Cancel can land while silence ranges are parsed, and those ranges are still returned.
    # Fix: Honour the stop flag before the silence list leaves this function.
    if should_stop is not None and should_stop():
        raise AnalysisCancelled()
    return ranges


def _ms_field(line: str, label: str) -> int:
    tail = line.split(label, 1)[1].strip().split()[0]
    return int(float(tail) * 1000)


def _complement(ranges: list[tuple[int, int]], duration_ms: int) -> list[tuple[int, int]]:
    cursor = 0
    speech: list[tuple[int, int]] = []
    for start, end in ranges:
        if start > cursor:
            speech.append((cursor, start))
        cursor = max(cursor, end)
    if cursor < duration_ms:
        speech.append((cursor, duration_ms))
    return speech


def _clamp(spans: list, duration_ms: int) -> None:
    for span in spans:
        span.start_ms = max(0, min(duration_ms - 1, span.start_ms))
        span.end_ms = max(span.start_ms + 1, min(duration_ms, span.end_ms))


def _scan_payload(observations, notes, screens, sightings) -> dict:
    from dataclasses import asdict

    return {
        "observations": [asdict(item) for item in observations],
        "notes": [asdict(item) for item in notes],
        "screens": [asdict(item) for item in screens],
        "sightings": [asdict(item) for item in sightings],
    }


def _restore_scan(saved):
    """A saved visual scan, or None when it is missing or does not have the expected shape."""
    if not isinstance(saved, dict):
        return None
    try:
        return (
            [Observation(**row) for row in saved["observations"]],
            [VisualNote(**row) for row in saved["notes"]],
            [Screen(**row) for row in saved["screens"]],
            [Sighting(**row) for row in saved["sightings"]],
        )
    except (KeyError, TypeError):
        return None


def _cut(path: Path, part, should_stop=None) -> Path:
    # Bugs vs Fixes
    # Bug: "-ss" before "-i" with "-c copy" starts at the keyframe before the requested time, so a
    # window's picture could begin seconds early while its observation times were offset by the requested
    # start. Fix: re-encode the short window (frame-accurate), which also guarantees a decodable clip.
    dest = path.with_name(f"{path.stem}-{part.index}{path.suffix}")
    start = part.source_start_ms / 1000
    duration = part.duration_ms / 1000
    run_command(
        [
            "ffmpeg",
            "-y",
            "-ss",
            f"{start:.3f}",
            "-i",
            str(path),
            "-t",
            f"{duration:.3f}",
            "-c:v",
            "libx264",
            "-preset",
            "veryfast",
            "-crf",
            "24",
            "-c:a",
            "aac",
            "-movflags",
            "+faststart",
            str(dest),
        ],
        check=True,
        capture_output=True,
        stdin=subprocess.DEVNULL,
        timeout=MEDIA_TIMEOUT_SECONDS,
        should_stop=should_stop,
    )
    # Bugs vs Fixes
    # Bug: A cancelled meeting still returns the cut window after ffmpeg finishes.
    # Fix: Stop after the cut and remove the window if the meeting is already cancelled.
    if should_stop is not None and should_stop():
        dest.unlink(missing_ok=True)
        raise AnalysisCancelled()
    return dest


def _put_object(path: Path, key: str, *, aws_bucket: str | None = None, should_stop=None) -> str:
    # Bugs vs Fixes
    # Bug: The object went up without a video content type, and Pegasus
    # answered that the video was unprocessable.
    # Fix: Set the object content type to video/mp4 on the upload.
    if aws_bucket:
        # Pegasus input goes to a real AWS bucket with the normal AWS credential chain, never MinIO.
        bucket = aws_bucket
        endpoint = ""
    else:
        bucket = os.environ.get("QUOTIENT_MEDIA_BUCKET", "").strip()
        if not bucket:
            if os.environ.get("QUOTIENT_ENVIRONMENT", "").strip().lower() != "local":
                raise RuntimeError("QUOTIENT_MEDIA_BUCKET must be configured outside local development")
            bucket = _BUCKET
        endpoint = os.environ.get("QUOTIENT_S3_ENDPOINT_URL", "").strip()
    uri = f"s3://{bucket}/{key}"
    command = [
        "aws",
        "s3",
        "cp",
        str(path),
        uri,
        "--region",
        os.environ.get("AWS_REGION", "ap-southeast-2"),
    ]
    if endpoint:
        command.extend(["--endpoint-url", endpoint])
    command.extend(
        [
            "--content-type",
            "video/mp4",
            "--only-show-errors",
        ]
    )
    upload_env = None
    if endpoint:
        # MinIO credentials must not replace the worker's AWS identity. Bedrock
        # uses the normal process credential chain while this child alone gets
        # credentials for the developer's local S3-compatible service.
        access_key = os.environ.get("QUOTIENT_S3_ACCESS_KEY_ID", "")
        secret_key = os.environ.get("QUOTIENT_S3_SECRET_ACCESS_KEY", "")
        if bool(access_key) != bool(secret_key):
            raise RuntimeError("Local S3 credentials must include both access and secret keys")
        upload_env = os.environ.copy()
        if access_key and secret_key:
            upload_env["AWS_ACCESS_KEY_ID"] = access_key
            upload_env["AWS_SECRET_ACCESS_KEY"] = secret_key
            upload_env.pop("AWS_SESSION_TOKEN", None)
    completed = run_command(
        command,
        capture_output=True,
        text=True,
        stdin=subprocess.DEVNULL,
        env=upload_env,
        timeout=UPLOAD_TIMEOUT_SECONDS,
        should_stop=should_stop,
    )
    # Bugs vs Fixes
    # Bug: A cancelled meeting still returns the uploaded window URI after aws s3 cp finishes.
    # Fix: Stop after the upload if the meeting is already cancelled.
    if should_stop is not None and should_stop():
        raise AnalysisCancelled()
    if completed.returncode != 0:
        # Keep the failure useful without copying arbitrary CLI output into the
        # meeting's public failure message (which may contain account details).
        diagnostic = (completed.stderr or "").casefold()
        if "session has expired" in diagnostic or "expiredtoken" in diagnostic:
            reason = "AWS session expired; reauthenticate with `aws login`"
        elif "accessdenied" in diagnostic or "access denied" in diagnostic or "not authorized" in diagnostic:
            reason = "AWS credentials lack permission to upload the media object"
        elif "could not connect" in diagnostic or "connection timed out" in diagnostic:
            reason = "S3 endpoint could not be reached; check endpoint and network connectivity"
        else:
            reason = "check AWS credentials, bucket configuration, and upload permissions"
        raise RuntimeError(f"S3 upload failed: {reason}")
    return uri
