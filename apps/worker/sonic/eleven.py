# Motivation vs Logic
# Motivation: ElevenLabs Scribe v2 is the other ready transcription model in FreeRouter, and the
# copied keys authenticated on 28 December 2026. Word timestamps keep quote times usable.
# Logic: POST WAV chunks to /v1/speech-to-text with model_id scribe_v2 and timestamps_granularity
# word, rotate keys, and return timed spans through sonic.speech.

from __future__ import annotations

import urllib.error
import urllib.request

from bedrock.chat import numbered_keys
from bedrock.wire import _open_http
from errors import AnalysisCancelled, NotInvocable
from sonic.speech import multipart, read_json, transcribe_chunks

BASE_URL = "https://api.elevenlabs.io"
MODEL = "scribe_v2"


def load_keys() -> list[str]:
    return numbered_keys("ELEVENLABS_API_KEY_", "ELEVENLABS_API_KEYS")


def available() -> bool:
    return bool(load_keys())


class ElevenClient:
    def __init__(self, keys: list[str] | None = None, opener=None):
        self._keys = keys
        self._opener = opener
        self.should_stop = None

    def transcribe(self, pcm: bytes, *, meeting_id: str, speech_spans=None, table=None, context=None):
        keys = self._keys if self._keys is not None else load_keys()
        if not keys:
            raise NotInvocable(MODEL, "elevenlabs-unavailable")

        def post(wav: bytes) -> dict:
            last = "no attempt"
            for key in keys:
                if self.should_stop is not None and self.should_stop():
                    raise AnalysisCancelled()
                body, content_type = multipart(
                    {"model_id": MODEL, "timestamps_granularity": "word", "tag_audio_events": "false"},
                    "file",
                    "chunk.wav",
                    wav,
                    "audio/wav",
                )
                request = urllib.request.Request(
                    f"{BASE_URL}/v1/speech-to-text",
                    data=body,
                    method="POST",
                    headers={"xi-api-key": key, "content-type": content_type, "user-agent": "Quotient/1.0"},
                )
                try:
                    if self._opener is not None:
                        status, payload = self._opener(request)
                    else:
                        # Bugs vs Fixes
                        # Bug: Cancel stops the next chunk, but the ElevenLabs upload already in flight keeps the socket until the 180 s timeout.
                        # Fix: Open the speech-to-text call through the shared cancellable HTTP path.
                        status, payload = _open_http(request, 180, self.should_stop)
                except AnalysisCancelled:
                    raise
                except urllib.error.HTTPError as exc:
                    last = f"HTTP {exc.code}"
                    if exc.code in {401, 403, 429}:
                        continue
                    raise
                except (urllib.error.URLError, TimeoutError, OSError) as exc:
                    last = type(exc).__name__
                    continue
                if status >= 400:
                    last = f"HTTP {status}"
                    continue
                return read_json(payload)
            raise NotInvocable(MODEL, f"elevenlabs-exhausted: {last}")

        return transcribe_chunks(pcm, meeting_id=meeting_id, post=post, session_prefix="eleven", should_stop=self.should_stop)
