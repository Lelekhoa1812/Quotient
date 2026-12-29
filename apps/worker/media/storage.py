# Motivation vs Logic
# Motivation: A meeting uploaded from the portal has to reach the worker. The browser
# cannot write to the worker's disk. On this computer with no S3 endpoint, that PUT
# writes the file to disk. With MinIO or AWS, it is a short-lived signed PUT.
# The worker reads the stored object back before analysis.
# Logic: Local disk mode writes uploads under the local upload root. Otherwise one
# botocore client per call. With QUOTIENT_S3_ENDPOINT_URL set (local MinIO) it uses
# QUOTIENT_S3_* credentials only. Upload keys live under uploads/<task_id>/ and are
# minted here, never taken from the client.

from __future__ import annotations

import os
import re
import tempfile
from pathlib import Path

UPLOAD_PREFIX = "uploads/"
CONTEXT_PREFIX = "context/"
CONTEXT_MAX_FILES = 20
CONTEXT_MAX_FILE_BYTES = 25 * 1024**2
CONTEXT_MAX_TOTAL_BYTES = 100 * 1024**2
# What the converter can turn into Markdown without a model or the network. Images, audio, video and
# archives are refused on purpose: an image needs OCR or a vision model, and an archive can hide a bomb.
CONTEXT_EXTENSIONS = frozenset({
    ".pdf", ".docx", ".pptx", ".xlsx", ".xls", ".csv", ".json", ".xml", ".html", ".htm", ".md", ".markdown", ".txt", ".epub",
})
UPLOAD_URL_SECONDS = 900
MAX_UPLOAD_BYTES = 5 * 1024**3  # upload cap for a disk PUT or a signed PUT
_ALLOWED_TYPES = re.compile(r"^(audio|video)/[a-z0-9.+-]+$")
TRANSCRIPT_MAX_BYTES = 50 * 1024**2
# A transcript is accepted by its extension; the type the browser sent only has to be one a transcript can carry,
# because browsers send "" or application/octet-stream for .srt and .md.
_TRANSCRIPT_TYPES = re.compile(
    r"^(text/[a-z0-9.+-]+|application/(pdf|json|rtf|msword|octet-stream|x-subrip|x-rtf|vnd\.openxmlformats-officedocument\.wordprocessingml\.document))$"
)
_SAFE_NAME = re.compile(r"[^A-Za-z0-9._-]+")


class StorageUnavailable(RuntimeError):
    pass


def bucket_name() -> str:
    bucket = os.environ.get("QUOTIENT_MEDIA_BUCKET", "").strip()
    if bucket:
        return bucket
    if os.environ.get("QUOTIENT_ENVIRONMENT", "").strip().lower() == "local":
        return "axion-meeting-local"
    raise StorageUnavailable("QUOTIENT_MEDIA_BUCKET is not configured")


def _client():
    try:
        import botocore.session
        from botocore.config import Config
    except ImportError as exc:  # pragma: no cover - pinned in requirements.txt
        raise StorageUnavailable("botocore is not installed") from exc
    session = botocore.session.get_session()
    endpoint = os.environ.get("QUOTIENT_S3_ENDPOINT_URL", "").strip() or None
    kwargs: dict = {
        "region_name": os.environ.get("AWS_REGION", "ap-southeast-2"),
        "config": Config(signature_version="s3v4", s3={"addressing_style": "path"}, connect_timeout=5, read_timeout=60),
    }
    if endpoint:
        access = os.environ.get("QUOTIENT_S3_ACCESS_KEY_ID", "")
        secret = os.environ.get("QUOTIENT_S3_SECRET_ACCESS_KEY", "")
        if not access or not secret:
            raise StorageUnavailable("local S3 credentials are not configured")
        kwargs.update(endpoint_url=endpoint, aws_access_key_id=access, aws_secret_access_key=secret)
    return session.create_client("s3", **kwargs)


def safe_filename(name: str | None) -> str:
    base = Path(str(name or "")).name.strip()
    stem, dot, suffix = base.rpartition(".")
    if not dot:
        stem, suffix = base, ""
    clean_stem = _SAFE_NAME.sub("-", stem).strip(".-")[:110]
    clean_suffix = re.sub(r"[^A-Za-z0-9]", "", suffix)[:8]
    if not clean_stem:
        return "recording" + (f".{clean_suffix}" if clean_suffix else "")
    return clean_stem + (f".{clean_suffix}" if clean_suffix else "")


def upload_key(task_id: str, filename: str | None) -> str:
    task = re.sub(r"[^A-Za-z0-9_-]", "", task_id)[:64] or "task"
    return f"{UPLOAD_PREFIX}{task}/{safe_filename(filename)}"


def base_media_type(media_type: str | None) -> str:
    """The type without parameters: recorders send "video/webm;codecs=vp8,opus"."""
    return str(media_type or "").split(";", 1)[0].strip().lower()


def media_type_allowed(media_type: str | None) -> bool:
    return bool(_ALLOWED_TYPES.match(base_media_type(media_type)))


def is_transcript_upload(filename: str | None) -> bool:
    from transcript.parse import is_transcript_name

    return bool(filename) and is_transcript_name(str(filename))


def upload_allowed(filename: str | None, media_type: str | None) -> bool:
    """A recording by its media type, or a transcript by its file extension."""
    if media_type_allowed(media_type):
        return True
    return is_transcript_upload(filename) and bool(_TRANSCRIPT_TYPES.match(base_media_type(media_type) or "application/octet-stream"))


def local_disk_mode() -> bool:
    return os.environ.get("QUOTIENT_ENVIRONMENT", "").strip().lower() == "local" and not os.environ.get("QUOTIENT_S3_ENDPOINT_URL", "").strip()


def local_upload_root() -> Path:
    override = os.environ.get("QUOTIENT_LOCAL_UPLOAD_DIR", "").strip()
    if override:
        return Path(override)
    return Path(__file__).resolve().parents[3] / ".local" / "run" / "uploads"


def _local_two_part_path(key: str, prefix: str, root: Path) -> Path | None:
    if not isinstance(key, str) or not key.startswith(prefix):
        return None
    parts = key[len(prefix) :].split("/")
    if len(parts) != 2 or not parts[0] or not parts[1] or parts[0] in {".", ".."} or parts[1] in {".", ".."}:
        return None
    base = root.resolve()
    path = (base / parts[0] / parts[1]).resolve()
    if base not in path.parents:
        return None
    return path


def local_upload_path(key: str) -> Path | None:
    """Return the on-disk path for an uploads/ key, or None when the key is not a minted upload."""
    return _local_two_part_path(key, UPLOAD_PREFIX, local_upload_root())


def local_context_root() -> Path:
    override = os.environ.get("QUOTIENT_LOCAL_CONTEXT_DIR", "").strip()
    if override:
        return Path(override)
    return Path(__file__).resolve().parents[3] / ".local" / "run" / "context"


def local_object_path(key: str) -> Path | None:
    """Return the on-disk path for a minted upload or context key."""
    return local_upload_path(key) or _local_two_part_path(key, CONTEXT_PREFIX, local_context_root())


def local_head(key: str) -> dict | None:
    path = local_object_path(key)
    if path is None or not path.is_file():
        return None
    suffix = path.suffix.lower()
    guessed = {
        ".m4a": "audio/mp4",
        ".mp3": "audio/mpeg",
        ".wav": "audio/wav",
        ".mp4": "video/mp4",
        ".webm": "video/webm",
        ".mov": "video/quicktime",
    }.get(suffix, "application/octet-stream")
    return {"size": path.stat().st_size, "content_type": guessed}


def presign_put(key: str, media_type: str) -> str:
    return _client().generate_presigned_url(
        "put_object",
        Params={"Bucket": bucket_name(), "Key": key, "ContentType": media_type},
        ExpiresIn=UPLOAD_URL_SECONDS,
        HttpMethod="PUT",
    )


def head(key: str) -> dict | None:
    """Size and type of a stored object, or None when it does not exist."""
    # Bugs vs Fixes
    # Bug: Local upload completion asked AWS to HEAD the object, so a missing AWS login failed a file already on disk.
    # Fix: In local mode with no S3 endpoint, read the size from the upload directory.
    if local_disk_mode():
        return local_head(key)
    try:
        reply = _client().head_object(Bucket=bucket_name(), Key=key)
    except Exception as exc:  # botocore ClientError and connection errors
        code = getattr(exc, "response", {}).get("Error", {}).get("Code") if hasattr(exc, "response") else None
        if code in {"404", "NoSuchKey", "NotFound"}:
            return None
        raise StorageUnavailable("object storage could not be reached") from exc
    return {"size": int(reply.get("ContentLength") or 0), "content_type": str(reply.get("ContentType") or "")}


class TooLarge(FileNotFoundError):
    """The stored object is bigger than the caller allows."""


def download(key: str, directory: Path | None = None, max_bytes: int | None = None, should_stop=None) -> Path:
    """Copy an uploaded object to a private temporary file and return its path.

    With max_bytes the copy stops as soon as it would exceed it: the size a head check reported can be
    out of date, because an upload URL stays valid for a while and can be used again."""
    target_dir = Path(directory or tempfile.mkdtemp(prefix="quotient-upload-"))
    target = target_dir / safe_filename(key.rsplit("/", 1)[-1])
    if local_disk_mode():
        source = local_object_path(key)
        if source is None or not source.is_file():
            raise FileNotFoundError("the stored file is missing")
        target.write_bytes(source.read_bytes())
        if max_bytes is not None and target.stat().st_size > max_bytes:
            raise TooLarge("the uploaded recording is larger than the cap")
        return target
    try:
        body = _client().get_object(Bucket=bucket_name(), Key=key)["Body"]
        written = 0
        with open(target, "wb") as handle:
            for chunk in iter(lambda: body.read(1024 * 1024), b""):
                # Bugs vs Fixes
                # Bug: A cancelled meeting keeps copying the stored object until the download finishes.
                # Fix: Stop the copy as soon as the meeting is cancelled.
                if should_stop is not None and should_stop():
                    from errors import AnalysisCancelled

                    raise AnalysisCancelled()
                written += len(chunk)
                if max_bytes is not None and written > max_bytes:
                    raise TooLarge("the stored object is larger than allowed")
                handle.write(chunk)
    except TooLarge:
        target.unlink(missing_ok=True)
        raise
    except Exception as exc:
        from errors import AnalysisCancelled

        if isinstance(exc, AnalysisCancelled):
            target.unlink(missing_ok=True)
            raise
        # Bugs vs Fixes
        # Bug: A storage outage was wrapped as FileNotFoundError, so the meeting said the recording could not be found.
        # Fix: Keep a missing object as FileNotFoundError. Raise StorageUnavailable for any other read failure.
        target.unlink(missing_ok=True)
        code = getattr(exc, "response", {}).get("Error", {}).get("Code") if hasattr(exc, "response") else None
        if code in {"404", "NoSuchKey", "NotFound"}:
            raise FileNotFoundError("the uploaded recording could not be read from storage") from exc
        raise StorageUnavailable("object storage could not be reached") from exc
    # Bugs vs Fixes
    # Bug: A cancelled meeting still returns the copied recording after the last chunk is written.
    # Fix: Stop after the copy and remove the file if the meeting is already cancelled.
    if should_stop is not None and should_stop():
        from errors import AnalysisCancelled

        target.unlink(missing_ok=True)
        raise AnalysisCancelled()
    if not target.is_file() or target.stat().st_size == 0:
        raise FileNotFoundError("the uploaded recording is empty")
    return target


def context_extension(filename: str | None) -> str:
    base = str(filename or "").rsplit("/", 1)[-1].rsplit("\\", 1)[-1]
    return "." + base.rsplit(".", 1)[-1].lower() if "." in base else ""


def context_allowed(filename: str | None) -> bool:
    return context_extension(filename) in CONTEXT_EXTENSIONS


def context_key(batch_id: str, index: int, filename: str | None) -> str:
    """context/<batch>/<n>-<safe name>: minted here, never taken from the client."""
    batch = re.sub(r"[^A-Za-z0-9_-]", "", batch_id)[:64] or "batch"
    return f"{CONTEXT_PREFIX}{batch}/{int(index):02d}-{safe_filename(filename)}"
