# Motivation vs Logic
# Motivation: Fish Audio Transcribe 2 Pro is the transcription model FreeRouter already serves, and
# the copied keys authenticated on 28 December 2026.
# Logic: POST WAV chunks to https://api.fish.audio/v1/asr with the model header, rotate keys on
# 401/429, and return timed spans through sonic.speech. Fish defaults ignore_timestamps to true, so
# every request asks for word-level segments; local pyannote still owns speaker labels.

from __future__ import annotations

import json
import os
import re
import urllib.error
import urllib.request

from bedrock.chat import numbered_keys
from bedrock.wire import _open_http
from errors import AnalysisCancelled, NotInvocable
from sonic.speech import multipart, read_json, transcribe_chunks

BASE_URL = "https://api.fish.audio"
MODEL = "transcribe-2-pro"


def _keys_from_secret() -> list[str]:
    # Read {"keys": [...]} from the Secrets Manager secret named by FISH_SECRET_ARN, as NIM keys are.
    # Errors name only the exception type, never the secret or the cause text.
    arn = os.environ.get("FISH_SECRET_ARN", "").strip()
    if not arn:
        return []
    try:
        import botocore.session

        client = botocore.session.get_session().create_client(
            "secretsmanager", region_name=os.environ.get("AWS_REGION", "ap-southeast-2")
        )
        raw = client.get_secret_value(SecretId=arn).get("SecretString") or ""
    except Exception as exc:  # noqa: BLE001 - a missing grant must read as "not configured", never leak the cause
        print(f"fish secret unavailable: {type(exc).__name__}", flush=True)
        return []
    try:
        data = json.loads(raw)
    except ValueError:
        data = raw
    if isinstance(data, dict):
        values = data.get("keys") if isinstance(data.get("keys"), list) else list(data.values())
    elif isinstance(data, list):
        values = data
    else:
        values = re.split(r"[,\s]+", str(data))
    return [str(value).strip() for value in values if isinstance(value, str) and value.strip()]


def load_keys() -> list[str]:
    seen: list[str] = []
    for key in numbered_keys("FISH_AUDIO_API_KEY_", "FISH_AUDIO_API_KEYS") + _keys_from_secret():
        if key not in seen:
            seen.append(key)
    return seen


def available() -> bool:
    return bool(load_keys())


class FishClient:
    def __init__(self, keys: list[str] | None = None, opener=None):
        self._keys = keys
        self._opener = opener
        self.should_stop = None

    def transcribe(self, pcm: bytes, *, meeting_id: str, speech_spans=None, table=None, context=None):
        keys = self._keys if self._keys is not None else load_keys()
        if not keys:
            raise NotInvocable(MODEL, "fish-unavailable")

        def post(wav: bytes) -> dict:
            last = "no attempt"
            for key in keys:
                if self.should_stop is not None and self.should_stop():
                    raise AnalysisCancelled()
                # Bugs vs Fixes
                # Bug: Fish defaults ignore_timestamps to true, so ASR returned text with segments=[]
                # and Quotient stored one coarse span for the whole five-minute chunk.
                # Fix: Ask for word-level timestamps, drop event tags from the quote text, and leave
                # speaker labels to the local diarizer.
                body, content_type = multipart(
                    {"ignore_timestamps": "false", "tag_audio_events": "false", "diarize": "false"},
                    "audio",
                    "chunk.wav",
                    wav,
                    "audio/wav",
                )
                request = urllib.request.Request(
                    f"{BASE_URL}/v1/asr",
                    data=body,
                    method="POST",
                    headers={
                        "authorization": f"Bearer {key}",
                        "model": MODEL,
                        "content-type": content_type,
                        "user-agent": "Quotient/1.0",
                    },
                )
                try:
                    if self._opener is not None:
                        status, payload = self._opener(request)
                    else:
                        # Bugs vs Fixes
                        # Bug: Cancel stops the next chunk, but the Fish upload already in flight keeps the socket until the 180 s timeout.
                        # Fix: Open the ASR call through the shared cancellable HTTP path.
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
            raise NotInvocable(MODEL, f"fish-exhausted: {last}")

        return transcribe_chunks(pcm, meeting_id=meeting_id, post=post, session_prefix="fish", should_stop=self.should_stop)
