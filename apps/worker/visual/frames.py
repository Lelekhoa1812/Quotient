# Motivation vs Logic
# Motivation: A video model given a whole window of a meeting returned placeholder people and made-up table
# contents, and stamped nearly every screen at the start of its window. What is on a slide, in a shared
# application, or on a name tile has to be read from the picture itself, with its time known exactly.
# Logic: Sample frames at an even interval, read each one on its own with a vision model that may only copy
# what is legible, spend more reads only where the screen changed (and none on a picture already read), and turn the readings into screens (a frame that repeats the one before extends it) and
# name sightings (a name with the active-speaker mark is evidence about who is talking). A frame that cannot
# be read is skipped, never guessed; names that look like placeholders are dropped in code as a second guard.

from __future__ import annotations

import base64
import inspect
import re
import subprocess
import sys
import tempfile
from difflib import SequenceMatcher
from pathlib import Path

from errors import AnalysisCancelled, NotInvocable, SchemaRejected
from loop.pool import map_ordered
from pegasus.client import SCREEN_KINDS, Screen, Sighting
from registry.check import validate_json
from registry.ids import FRAME

FRAME_INTERVAL_MS = 8_000
BASE_FRAMES = 160  # evenly spaced reads
MAX_FRAMES = 300  # all reads of one recording; those past the base go only where the screen changed
SIGNATURE_WIDTH, SIGNATURE_HEIGHT = 320, 180
PIXEL_STEP = 24  # grey levels a pixel must move to count as changed
REPEAT_SHARE = 0.0005  # at most this share of changed pixels is the same picture
FRAME_WIDTH = 1280
FRAME_TIMEOUT_SECONDS = 120
SAME_SCREEN = 0.88  # text similarity above which two neighbouring frames show the same thing

_PLACEHOLDER = re.compile(
    r"^(john|jane|jon)\s+(doe|smith)$|^(bob|alice|mary)\s+(johnson|smith)$|^lorem\b|^(user|name|participant)\s*\d*$|^(presenter|host|speaker)$",
    re.I,
)


def frame_times(duration_ms: int, interval_ms: int = FRAME_INTERVAL_MS, limit: int = BASE_FRAMES) -> tuple[list[int], int]:
    """Times (ms) of the frames to read: the middle of each interval, so a frame stands for the stretch around it.
    The interval widens for a long recording so the number of frames stays under the limit."""
    if duration_ms <= 0:
        return [], interval_ms
    interval = max(interval_ms, -(-duration_ms // limit))
    # Stay clear of the very end: a seek to the last frame of a file can fail.
    last = max(0, duration_ms - 1000)
    return [min(last, start + interval // 2) for start in range(0, duration_ms, interval)], interval


def extract_frame(path: Path, at_ms: int, dest: Path, should_stop=None) -> Path:
    # Bugs vs Fixes
    # Bug: ffmpeg 8 will not write one jpeg unless -update 1 is set, and a
    # limited-range picture is rejected by the mjpeg encoder. Every later
    # frame of a normal recording was skipped.
    # Fix: Ask for a single image and convert to full-range jpeg before encode.
    from media.proc import run

    run(
        [
            "ffmpeg", "-v", "error", "-y", "-ss", f"{at_ms / 1000:.3f}", "-i", str(path),
            "-frames:v", "1", "-update", "1",
            "-vf", f"scale={FRAME_WIDTH}:-2,format=yuvj420p",
            "-q:v", "4", str(dest),
        ],
        check=True,
        capture_output=True,
        stdin=subprocess.DEVNULL,
        timeout=FRAME_TIMEOUT_SECONDS,
        should_stop=should_stop,
    )
    if not dest.is_file() or dest.stat().st_size == 0:
        raise subprocess.CalledProcessError(1, "ffmpeg", stderr=b"frame extract wrote no image")
    # Bugs vs Fixes
    # Bug: Cancel can land after the jpeg is written, and that frame path is still returned.
    # Fix: Honour the stop flag before the extracted frame leaves this function.
    if should_stop is not None and should_stop():
        raise AnalysisCancelled()
    return dest


def picture_signature(path: Path, should_stop=None) -> bytes | None:
    """A small grey copy of a frame, for telling whether two frames are the same picture. None when it cannot be made."""
    from media.proc import run

    try:
        done = run(
            ["ffmpeg", "-v", "error", "-i", str(path), "-vf", f"scale={SIGNATURE_WIDTH}:{SIGNATURE_HEIGHT},format=gray", "-f", "rawvideo", "-"],
            check=True,
            capture_output=True,
            stdin=subprocess.DEVNULL,
            timeout=FRAME_TIMEOUT_SECONDS,
            should_stop=should_stop,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    raw = done.stdout
    return raw if raw and len(raw) == SIGNATURE_WIDTH * SIGNATURE_HEIGHT else None


def same_picture(left: bytes | None, right: bytes | None) -> bool:
    """A repeat, down to the speaking mark on a name tile, so a reading of one holds for the other."""
    if left is None or right is None or len(left) != len(right):
        return False
    if left == right:
        return True
    changed = sum(1 for a, b in zip(left, right) if abs(a - b) > PIXEL_STEP)
    return changed <= len(left) * REPEAT_SHARE


def _request(prompt, schema: dict, image: bytes, model: str, region: str, cap: int, fallback: str | None = None) -> dict:
    encoded = base64.b64encode(image).decode("ascii")
    body = {
        "model": model,
        "region": region,
        "max_output_tokens": cap,
        "input": [
            {"role": "system", "content": [{"type": "input_text", "text": prompt.body}]},
            {"role": "user", "content": [{"type": "input_image", "image_url": f"data:image/jpeg;base64,{encoded}"}]},
        ],
        "text": {"format": {"type": "json_schema", "name": "meeting_frame_v1", "schema": schema, "strict": True}},
        # Bugs vs Fixes
        # Bug: Frame requests omit thinking, so NIM Super VL keeps thinking on even though the SLM plan turns it off.
        # Fix: Turn thinking off on every frame read, matching the SLM plan.
        "thinking": False,
    }
    # Bugs vs Fixes
    # Bug: A frame request named only the primary vision model, so NIM never tried the vision fallback before FrameReader switched models.
    # Fix: Send the vision fallback with the frame request.
    if fallback:
        body["fallback_models"] = [fallback]
    return body


_URL = re.compile(r"https?://\S+|\b[\w.-]+\.(?:com|au|net|org|io)(?:/\S*)?", re.I)
_UNREADABLE = re.compile(r"\[unreadable\]|\w*\.\.\.|…", re.I)
SAME_TITLE_OVERLAP = 0.4  # the same page shown again: the same heading and most of the same words
OTHER_TITLE_OVERLAP = 0.85


def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", text.casefold()).strip()


def _words(*texts: str) -> set[str]:
    """The words of a reading that say what the screen is: no URLs (a model misreads them differently every
    time) and no unreadable fragments, so the same page read twice compares as the same page."""
    joined = " ".join(texts)
    joined = _UNREADABLE.sub(" ", _URL.sub(" ", joined))
    return {word for word in re.findall(r"[a-z0-9$%#][a-z0-9$%#.,'-]{2,}", joined.casefold())}


def _clean_title(title: str) -> str:
    return _norm(_UNREADABLE.sub(" ", title))


def _overlap(a: set[str], b: set[str]) -> float:
    return len(a & b) / len(a | b) if a | b else 1.0


def _same_screen(left: dict, right: dict) -> bool:
    words_a, words_b = _words(left["title"], left["text"]), _words(right["title"], right["text"])
    if not words_a and not words_b:
        return _norm(left["details"]) == _norm(right["details"])
    same_title = bool(_clean_title(left["title"])) and _clean_title(left["title"]) == _clean_title(right["title"])
    return _overlap(words_a, words_b) >= (SAME_TITLE_OVERLAP if same_title else OTHER_TITLE_OVERLAP)


def _quality(reading: dict) -> tuple[int, int]:
    """Cleaner is better, then fuller: the fewest unreadable marks, then the most text."""
    text = reading["text"]
    return (-len(_UNREADABLE.findall(text)), len(text))


def _screen_changed(left: dict, right: dict) -> bool:
    a, b = left["screen"], right["screen"]
    if a["shown"] != b["shown"]:
        return True
    return bool(a["shown"]) and not _same_screen(a, b)


def change_points(results: dict[int, dict | None], room: int) -> list[int]:
    """Times midway between two read frames that show different screens, spread over the recording when there
    are more of them than reads left."""
    ordered = sorted(results)
    found = [
        (a + b) // 2
        for a, b in zip(ordered, ordered[1:])
        if b - a > FRAME_INTERVAL_MS and results[a] is not None and results[b] is not None and _screen_changed(results[a], results[b])
    ]
    if room <= 0:
        return []
    if len(found) <= room:
        return found
    return [found[index * len(found) // room] for index in range(room)]


def merge_readings(
    readings: list[tuple[int, dict]],
    interval_ms: int,
    duration_ms: int,
    meeting_id: str,
    should_stop=None,
) -> tuple[list[Screen], list[Sighting]]:
    """readings: (frame time ms, validated frame object) in time order."""
    # Bugs vs Fixes
    # Bug: Cancel can land while cached or live frame readings are merged, and the screens are still built and returned.
    # Fix: Honour the stop flag before each reading is merged.
    if should_stop is not None and should_stop():
        raise AnalysisCancelled()
    half = interval_ms // 2
    screens: list[dict] = []
    sightings: list[Sighting] = []
    for index, (at, reading) in enumerate(readings):
        if should_stop is not None and should_stop():
            raise AnalysisCancelled()
        # A frame stands for the stretch around it, up to halfway to its neighbours: the extra reads where the
        # screen changed are closer together than the even ones.
        before = (readings[index - 1][0] + at) // 2 if index else 0
        after = (at + readings[index + 1][0]) // 2 if index + 1 < len(readings) else duration_ms
        start, end = max(0, at - half, before), min(duration_ms, at + half, after)
        shown = reading["screen"]
        if shown["shown"] and (shown["text"].strip() or shown["details"].strip() or shown["title"].strip()):
            last = screens[-1] if screens else None
            # A screen is the same one if it carries on from the previous frame (nothing between them).
            if last is not None and start - last["end"] <= interval_ms and _same_screen(last, shown):
                last["end"] = end
                # Keep the cleanest, fullest reading of it: the same page is read a little differently each time.
                if _quality(shown) > _quality(last):
                    last.update(text=shown["text"], details=shown["details"] or last["details"], title=shown["title"] or last["title"], kind=shown["kind"])
            else:
                screens.append({**{k: shown[k] for k in ("kind", "title", "text", "details")}, "start": start, "end": end})
        for person in reading["people"]:
            name = person["name"].strip()
            if not name or _PLACEHOLDER.match(name):
                continue
            sightings.append(
                Sighting(
                    id=f"{meeting_id}-frame-{at}-{len(sightings)}",
                    name=name,
                    speaking=person["speaking"] is True,
                    cue=person["cue"],
                    start_ms=start,
                    end_ms=end,
                )
            )
    rows = [
        Screen(
            id=f"{meeting_id}-screen-f{index}",
            kind=item["kind"] if item["kind"] in SCREEN_KINDS else "other",
            title=re.sub(r"\s*\[unreadable\]?", "", item["title"]).strip(" |-")[:200],
            text=item["text"].strip()[:4000],
            details=item["details"].strip()[:3000],
            start_ms=item["start"],
            end_ms=item["end"],
        )
        for index, item in enumerate(screens)
    ]
    # Bugs vs Fixes
    # Bug: Cancel can land while the merged screens are being built, and those screens are still returned.
    # Fix: Honour the stop flag before the merged screens leave this function.
    if should_stop is not None and should_stop():
        raise AnalysisCancelled()
    return rows, sightings


class FrameReader:
    def __init__(self, registry, transport, *, model: str, fallback: str | None, region: str, cap: int):
        self.registry = registry
        self.transport = transport
        self.model, self.fallback, self.region, self.cap = model, fallback, region, cap

    def read(self, path: Path, duration_ms: int, meeting_id: str, should_stop=None) -> tuple[list[Screen], list[Sighting], int]:
        """Returns screens, sightings and how many frames could not be read."""
        readings, interval, failed = self.read_frames(path, duration_ms, should_stop)
        screens, sightings = merge_readings(readings, interval, duration_ms, meeting_id, should_stop=should_stop)
        return screens, sightings, failed

    def read_frames(self, path: Path, duration_ms: int, should_stop=None) -> tuple[list[tuple[int, dict]], int, int]:
        """The raw frame readings (time, object) in time order, the interval between frames, and how many failed.
        Kept apart from merging so a saved reading can be merged again when the merge rules improve."""
        times, interval = frame_times(duration_ms)
        prompt = self.registry.prompt(FRAME)
        schema = self.registry.schema_for(FRAME)
        with tempfile.TemporaryDirectory(prefix="quotient-frames-") as scratch:
            def extract(at: int):
                # Bugs vs Fixes
                # Bug: Cancel marks the remaining frames unread and lets the meeting continue, and the vision call already in flight ignores the stop flag.
                # Fix: Raise AnalysisCancelled on stop, and pass that flag into respond when the transport accepts it.
                if should_stop is not None and should_stop():
                    raise AnalysisCancelled()
                try:
                    picture = extract_frame(path, at, Path(scratch) / f"f{at}.jpg", should_stop=should_stop)
                    return at, picture, picture_signature(picture, should_stop=should_stop)
                except AnalysisCancelled:
                    raise
                except Exception as skipped:
                    if not isinstance(skipped, (RuntimeError, TimeoutError, OSError, subprocess.SubprocessError)):
                        raise
                    print(f"frame {at} skipped: {type(skipped).__name__}", file=sys.stderr, flush=True)
                    return at, None, None

            def one(at: int, picture: Path):
                if should_stop is not None and should_stop():
                    raise AnalysisCancelled()
                try:
                    image = picture.read_bytes()
                    # Bugs vs Fixes
                    # Bug: Cancel can land while the sampled jpeg is read, and the vision call still starts.
                    # Fix: Stop after that read if the meeting is already cancelled.
                    if should_stop is not None and should_stop():
                        raise AnalysisCancelled()
                    request = _request(prompt, schema, image, self.model, self.region, self.cap, self.fallback)

                    def ask(body):
                        parameters = inspect.signature(self.transport.respond).parameters
                        if should_stop is not None and (
                            "should_stop" in parameters
                            or any(item.kind == inspect.Parameter.VAR_KEYWORD for item in parameters.values())
                        ):
                            return self.transport.respond(body, should_stop=should_stop)
                        return self.transport.respond(body)

                    def read():
                        try:
                            return ask(request)
                        except NotInvocable:
                            if not self.fallback:
                                raise
                            return ask({**request, "model": self.fallback})

                    try:
                        response = read()
                    except TimeoutError:
                        response = read()  # one model read can time out on a busy host; a second try is cheap
                    return validate_json(response.get("output_text", ""), schema)
                except AnalysisCancelled:
                    raise
                except NotInvocable:
                    # Bugs vs Fixes
                    # Bug: Missing vision-model access is treated as an unread frame, so the meeting keeps analysing without names.
                    # Fix: Let NotInvocable leave the frame reader unchanged.
                    raise
                except Exception as skipped:
                    from bedrock.chat import ChatUnavailable
                    from bedrock.nim import NimUnavailable
                    from bedrock.wire import BedrockUnavailable

                    # Bugs vs Fixes
                    # Bug: A missing OpenRouter, NIM, or Bedrock key is a RuntimeError, so a frame was skipped and the meeting kept analysing.
                    # Fix: Let ChatUnavailable, NimUnavailable, and BedrockUnavailable leave the frame reader unchanged.
                    if isinstance(skipped, (ChatUnavailable, NimUnavailable, BedrockUnavailable)):
                        raise
                    if not isinstance(skipped, (SchemaRejected, RuntimeError, TimeoutError, OSError, subprocess.SubprocessError)):
                        raise
                    print(f"frame {at} skipped: {type(skipped).__name__}", file=sys.stderr, flush=True)
                    return None

            def read_run(run: list[tuple[int, Path]]):
                # The frames of one run are the same picture: one reading serves all, and a second frame is
                # tried if the first cannot be read.
                for at, picture in run[:2]:
                    data = one(at, picture)
                    if data is not None:
                        return data
                return None

            def read_at(wanted: list[int]) -> dict[int, dict | None]:
                out: dict[int, dict | None] = {}
                runs: list[list[tuple[int, Path]]] = []
                reference: bytes | None = None
                for at, picture, signature in map_ordered(extract, wanted, should_stop=should_stop):
                    if picture is None:
                        out[at] = None
                        continue
                    if runs and same_picture(reference, signature):
                        runs[-1].append((at, picture))
                    else:
                        runs.append([(at, picture)])
                        reference = signature
                for run, data in zip(runs, map_ordered(read_run, runs, should_stop=should_stop)):
                    for at, _ in run:
                        out[at] = data
                return out

            results = read_at(times)
            spent = len(times)
            while extra := change_points(results, MAX_FRAMES - spent):
                results.update(read_at(extra))
                spent += len(extra)
        readings = [(at, results[at]) for at in sorted(results) if results[at] is not None]
        # Bugs vs Fixes
        # Bug: Cancel can land after the last frame is read, and those readings are still returned.
        # Fix: Honour the stop flag before the frame scan returns.
        if should_stop is not None and should_stop():
            raise AnalysisCancelled()
        return readings, interval, len(results) - len(readings)
