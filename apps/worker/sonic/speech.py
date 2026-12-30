# Motivation vs Logic
# Motivation: Fish Audio and ElevenLabs return a whole-file transcript, while the rest of Quotient
# expects timed speech spans. A meeting can also be longer than one upload.
# Logic: Wrap 16 kHz PCM as WAV, cut it into five-minute chunks, POST each chunk, then turn vendor
# segments or words into Span rows. Word-level timings are grouped into utterances. When the vendor
# gives only text, bind that text to the chunk clock.

from __future__ import annotations

import io
import json
import uuid
import wave
from collections.abc import Callable

from errors import AnalysisCancelled
from graph.span import Span
from media.pcm import SAMPLE_RATE

CHUNK_SECONDS = 5 * 60
CHUNK_SAMPLES = CHUNK_SECONDS * SAMPLE_RATE


def pcm_to_wav(pcm: bytes) -> bytes:
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(SAMPLE_RATE)
        handle.writeframes(pcm)
    return buffer.getvalue()


def chunk_pcm(pcm: bytes) -> list[tuple[int, bytes]]:
    width = CHUNK_SAMPLES * 2
    if not pcm:
        return []
    chunks = [(offset // 2, pcm[offset : offset + width]) for offset in range(0, len(pcm), width)]
    # Bugs vs Fixes
    # Bug: A recording a fraction over a multiple of five minutes left a last chunk of under 0.08 seconds.
    # Fish rejects that with HTTP 400, so the whole meeting failed after the rest had been transcribed.
    # Fix: A last chunk shorter than a second goes with the chunk before it.
    if len(chunks) > 1 and len(chunks[-1][1]) < SAMPLE_RATE * 2:
        _, tail = chunks.pop()
        start, body = chunks[-1]
        chunks[-1] = (start, body + tail)
    return chunks


def _ms(value: object) -> int | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    if value < 0:
        return None
    # Vendors mix seconds and milliseconds. Values above 10_000 for a five-minute chunk are ms.
    number = float(value)
    return int(number if number > 10_000 else number * 1000)


def spans_from_payload(payload: dict, *, meeting_id: str, offset_ms: int, duration_ms: int, session_id: str) -> list[Span]:
    """Turn one vendor reply into speech spans whose times sit on the meeting clock."""
    rows: list[tuple[int, int, str]] = []
    segments = payload.get("segments") if isinstance(payload.get("segments"), list) else []
    words = payload.get("words") if isinstance(payload.get("words"), list) else []
    source = segments or words
    for item in source:
        if not isinstance(item, dict):
            continue
        text = str(item.get("text") or item.get("word") or "").strip()
        if not text or item.get("type") == "spacing":
            continue
        start = _ms(item.get("start") if item.get("start") is not None else item.get("start_ms"))
        end = _ms(item.get("end") if item.get("end") is not None else item.get("end_ms"))
        if start is None:
            continue
        if end is None or end <= start:
            end = start + 1
        rows.append((start, end, text))
    # Fish and ElevenLabs both return word-level timings. Group them into utterance spans so quote
    # search and diarization see the same shape Sonic already produces.
    if rows and ((words and not segments) or (segments and _word_level(segments))):
        rows = _group_words(rows)
    spans: list[Span] = []
    if rows:
        for index, (start, end, text) in enumerate(rows):
            spans.append(
                Span(
                    id=f"{meeting_id}-{session_id}-{index}",
                    meeting_id=meeting_id,
                    kind="speech",
                    start_ms=offset_ms + start,
                    end_ms=offset_ms + max(end, start + 1),
                    raw_text=text,
                    session_id=session_id,
                    coarse=False,
                )
            )
        return spans
    text = str(payload.get("text") or "").strip()
    if not text:
        return []
    return [
        Span(
            id=f"{meeting_id}-{session_id}-0",
            meeting_id=meeting_id,
            kind="speech",
            start_ms=offset_ms,
            end_ms=offset_ms + max(duration_ms, 1),
            raw_text=text,
            session_id=session_id,
            coarse=True,
        )
    ]


def _word_level(items: list) -> bool:
    texts = [str(item.get("text") or item.get("word") or "").strip() for item in items if isinstance(item, dict)]
    texts = [text for text in texts if text]
    if len(texts) < 2:
        return False
    spaced = sum(1 for text in texts if " " in text)
    return spaced * 2 < len(texts)


def _group_words(words: list[tuple[int, int, str]], gap_ms: int = 800) -> list[tuple[int, int, str]]:
    groups: list[tuple[int, int, str]] = []
    start, end, parts = words[0][0], words[0][1], [words[0][2]]
    for word_start, word_end, text in words[1:]:
        if word_start - end > gap_ms:
            groups.append((start, end, " ".join(parts)))
            start, end, parts = word_start, word_end, [text]
        else:
            end = max(end, word_end)
            parts.append(text)
    groups.append((start, end, " ".join(parts)))
    return groups


def transcribe_chunks(
    pcm: bytes,
    *,
    meeting_id: str,
    post: Callable[[bytes], dict],
    session_prefix: str,
    should_stop=None,
) -> tuple[list[Span], list]:
    spans: list[Span] = []
    for index, (sample_lo, chunk) in enumerate(chunk_pcm(pcm)):
        if should_stop is not None and should_stop():
            raise AnalysisCancelled()
        offset_ms = int(sample_lo * 1000 // SAMPLE_RATE)
        duration_ms = int((len(chunk) // 2) * 1000 // SAMPLE_RATE)
        session_id = f"{session_prefix}-{index}"
        try:
            payload = post(pcm_to_wav(chunk))
        except AnalysisCancelled:
            # Bugs vs Fixes
            # Bug: A cancelled chunk looks like a vendor miss, so the meeting keeps going with an omitted speech span.
            # Fix: Let AnalysisCancelled leave the chunk loop unchanged.
            raise
        except Exception as exc:
            from errors import NotInvocable

            # Bugs vs Fixes
            # Bug: Missing Fish or ElevenLabs access looks like a vendor miss, so the meeting keeps going with omitted speech.
            # Fix: Let NotInvocable leave the chunk loop unchanged.
            if isinstance(exc, NotInvocable):
                raise
            spans.append(
                Span(
                    id=f"{meeting_id}-{session_id}-untranscribed",
                    meeting_id=meeting_id,
                    kind="speech",
                    start_ms=offset_ms,
                    end_ms=offset_ms + max(duration_ms, 1),
                    raw_text="",
                    session_id=session_id,
                    coarse=True,
                    omitted=True,
                )
            )
            continue
        if not isinstance(payload, dict):
            payload = {"text": ""}
        spans.extend(
            spans_from_payload(
                payload,
                meeting_id=meeting_id,
                offset_ms=offset_ms,
                duration_ms=duration_ms,
                session_id=session_id,
            )
        )
    # Bugs vs Fixes
    # Bug: Cancel can land after the last Fish or ElevenLabs chunk is transcribed, and those spans are still returned.
    # Fix: Stop before the transcript leaves transcribe_chunks() if the meeting is already cancelled.
    if should_stop is not None and should_stop():
        raise AnalysisCancelled()
    return spans, []


def multipart(fields: dict[str, str], file_field: str, filename: str, content: bytes, content_type: str) -> tuple[bytes, str]:
    boundary = uuid.uuid4().hex
    lines: list[bytes] = []
    for name, value in fields.items():
        lines.append(f"--{boundary}\r\nContent-Disposition: form-data; name=\"{name}\"\r\n\r\n{value}\r\n".encode())
    lines.append(
        (
            f"--{boundary}\r\nContent-Disposition: form-data; name=\"{file_field}\"; filename=\"{filename}\"\r\n"
            f"Content-Type: {content_type}\r\n\r\n"
        ).encode()
        + content
        + b"\r\n"
    )
    lines.append(f"--{boundary}--\r\n".encode())
    return b"".join(lines), f"multipart/form-data; boundary={boundary}"


def read_json(payload: bytes) -> dict:
    data = json.loads(payload)
    if not isinstance(data, dict):
        raise ValueError("transcription reply was not an object")
    return data
