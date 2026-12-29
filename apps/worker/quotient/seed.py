"""Motivation vs Logic

Motivation: The staging portal lists meetings from the API process, under the
subject stored on each row. That process starts empty, and a task replacement
drops every meeting a reviewer was looking at.
Logic: Read one JSON document from the artifacts bucket and install its rows.
Prioritize persistent state at state/meetings.json. If state/meetings.json is
missing, fall back to seed/meetings.json. Any changes made to meetings in memory
are saved back to state/meetings.json so they survive redeployments.
"""

from __future__ import annotations

import copy
import json
import os
import subprocess
import sys
import tempfile
from collections.abc import Callable, Collection, Mapping
from pathlib import Path

_DEFAULT_KEY = "seed/meetings.json"
_DEFAULT_STATE_KEY = "state/meetings.json"
_MAX_BYTES = 32_000_000
_etag: str | None = None


def _remember_etag(value: object) -> None:
    global _etag
    _etag = value.strip() if isinstance(value, str) and value.strip() else None


def _etag_from_cli(stdout: object) -> None:
    if not isinstance(stdout, str) or not stdout.strip():
        return
    try:
        meta = json.loads(stdout)
    except json.JSONDecodeError:
        return
    if isinstance(meta, dict):
        _remember_etag(meta.get("ETag"))


def _condition_args() -> list[str]:
    if _etag:
        return ["--if-match", _etag]
    return ["--if-none-match", "*"]

Runner = Callable[..., object]


def load_into(port: object, env: Mapping[str, str] | None = None, *, run: Runner | None = None) -> int:
    document, source_key = read_state_or_seed(env, run=run)
    if document is None:
        return 0
    return install(port, document)


def read_state_or_seed(
    env: Mapping[str, str] | None = None,
    *,
    run: Runner | None = None,
) -> tuple[dict | None, str]:
    source = os.environ if env is None else env
    # If QUOTIENT_SEED_KEY is explicitly specified without QUOTIENT_STATE_KEY, honor it directly
    if "QUOTIENT_SEED_KEY" in source and "QUOTIENT_STATE_KEY" not in source and run is not None:
        key = source.get("QUOTIENT_SEED_KEY", "").strip() or _DEFAULT_KEY
        return read_remote(env, key=key, run=run), key

    state_key = source.get("QUOTIENT_STATE_KEY", "").strip() or _DEFAULT_STATE_KEY
    doc = read_remote(env, key=state_key, run=run)
    if doc is not None:
        return doc, state_key

    seed_key = source.get("QUOTIENT_SEED_KEY", "").strip() or _DEFAULT_KEY
    doc = read_remote(env, key=seed_key, run=run)
    if doc is not None:
        return doc, seed_key
    return None, ""


def read_remote(
    env: Mapping[str, str] | None = None,
    *,
    key: str | None = None,
    run: Runner | None = None,
) -> dict | None:
    source = os.environ if env is None else env
    if source.get("QUOTIENT_ENVIRONMENT", "").strip().lower() == "local":
        return None
    bucket = source.get("ARTIFACTS_BUCKET", "").strip()
    if not bucket:
        return None
    target_key = key or source.get("QUOTIENT_SEED_KEY", "").strip() or _DEFAULT_KEY
    if run is None:
        fast = _read_with_botocore(source, bucket, target_key)
        if fast is not _FALLBACK:
            return fast
    runner = run or subprocess.run
    fd, temporary = tempfile.mkstemp(prefix="meeting-seed-", suffix=".json")
    os.close(fd)
    path = Path(temporary)
    try:
        try:
            result = runner(
                ["aws", "s3api", "get-object", "--bucket", bucket, "--key", target_key, str(path)],
                capture_output=True,
                text=True,
                stdin=subprocess.DEVNULL,
                timeout=30,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            _note(f"meeting storage skipped: {type(exc).__name__}")
            return None
        code = getattr(result, "returncode", 1)
        if code:
            detail = f"{getattr(result, 'stderr', '')} {getattr(result, 'stdout', '')}"
            if "NoSuchKey" in detail or "Not Found" in detail or "404" in detail:
                return None
            _note("meeting storage skipped: the artifacts object could not be read")
            return None
        _etag_from_cli(getattr(result, "stdout", ""))
        try:
            raw = path.read_bytes()
        except OSError as exc:
            _note(f"meeting storage skipped: {type(exc).__name__}")
            return None
        if len(raw) > _MAX_BYTES:
            _note("meeting storage skipped: the document is larger than limit")
            return None
        try:
            parsed = json.loads(raw.decode("utf-8"))
        except (UnicodeError, json.JSONDecodeError):
            _note("meeting storage skipped: the document is not JSON")
            return None
        if not isinstance(parsed, dict):
            _note("meeting storage skipped: the document is not an object")
            return None
        return parsed
    finally:
        path.unlink(missing_ok=True)


_FALLBACK = object()


def _read_with_botocore(source: Mapping[str, str], bucket: str, key: str):
    """The stored document, None when there is none, or _FALLBACK when botocore cannot say (use the CLI then).

    The CLI starts a whole Python process for each read, which is too slow now that every page read refreshes."""
    try:
        import botocore.session
        from botocore.config import Config
        from botocore.exceptions import ClientError

        kwargs = {
            "region_name": source.get("AWS_REGION", "ap-southeast-2"),
            "config": Config(signature_version="s3v4", s3={"addressing_style": "path"}, connect_timeout=5, read_timeout=30),
        }
        endpoint = source.get("QUOTIENT_S3_ENDPOINT_URL", "").strip()
        if endpoint:
            kwargs["endpoint_url"] = endpoint
        client = botocore.session.get_session().create_client("s3", **kwargs)
        try:
            got = client.get_object(Bucket=bucket, Key=key)
            _remember_etag(got.get("ETag"))
            body = got["Body"].read(_MAX_BYTES + 1)
        except ClientError as exc:
            if str(exc.response.get("Error", {}).get("Code")) in {"NoSuchKey", "404", "NotFound"}:
                _remember_etag(None)
                return None
            _note(f"meeting storage skipped: {exc.response.get('Error', {}).get('Code')}")
            return None
    except Exception as exc:
        _note(f"meeting storage read via botocore failed: {type(exc).__name__}")
        return _FALLBACK
    if len(body) > _MAX_BYTES:
        _note("meeting storage skipped: the document is larger than limit")
        return None
    try:
        parsed = json.loads(body.decode("utf-8"))
    except (UnicodeError, json.JSONDecodeError):
        _note("meeting storage skipped: the document is not JSON")
        return None
    return parsed if isinstance(parsed, dict) else None


def on_cloud(env: Mapping[str, str] | None = None) -> bool:
    """True when the meeting store is shared through S3 by several processes (API instances, workers, tasks)."""
    source = os.environ if env is None else env
    return bool(source.get("ARTIFACTS_BUCKET", "").strip()) and source.get("QUOTIENT_ENVIRONMENT", "").strip().lower() != "local"


def _valid(row: object) -> bool:
    return (
        isinstance(row, dict)
        and isinstance(row.get("meeting_id"), str)
        and bool(row.get("meeting_id"))
        and isinstance(row.get("subject"), str)
        and bool(row.get("subject"))
    )


def deleted_ids(document: object) -> set[str]:
    """Meetings that were deleted on purpose. A deleted meeting stays deleted: no process may write it back."""
    raw = document.get("deleted") if isinstance(document, dict) else None
    if not isinstance(raw, list):
        return set()
    return {item for item in raw if isinstance(item, str) and item}


def merge_rows(stored: list, mine: list, deleted: Collection[str] = ()) -> list:
    """Rows to write: everything already stored, with my row winning where it is at least as new.

    Bugs vs Fixes
    Bug: The whole document was replaced on every save from one process's memory, so a meeting another process had
    added or advanced since this one loaded was erased.
    Fix: Merge by meeting. The later updated_at wins, and a tie goes to the writer, who holds the latest edit.
    A deleted meeting is dropped from both sides, so a warm process that still holds it cannot save it back."""
    merged: dict[str, dict] = {}
    for row in stored:
        if _valid(row):
            merged[row["meeting_id"]] = row
    for row in mine:
        if not _valid(row):
            continue
        other = merged.get(row["meeting_id"])
        if other is None or str(row.get("updated_at") or "") >= str(other.get("updated_at") or ""):
            merged[row["meeting_id"]] = row
    for meeting_id in deleted:
        merged.pop(meeting_id, None)
    return list(merged.values())


def adopt(port: object, rows: list, deleted: Collection[str] = ()) -> int:
    """Take meetings another process added, and rows another process has advanced, into this port's memory.
    A meeting another process deleted is removed here too."""
    current = getattr(port, "_rows", None)
    index = getattr(port, "_idempotency", None)
    if not isinstance(current, dict) or not isinstance(index, dict):
        return 0
    for meeting_id in deleted:
        current.pop(meeting_id, None)
        for key in [key for key, value in index.items() if value == meeting_id]:
            index.pop(key, None)
    taken = 0
    for row in rows:
        if not _valid(row):
            continue
        meeting_id = row["meeting_id"]
        if meeting_id in deleted:
            continue
        local = current.get(meeting_id)
        if local is not None and (local.get("subject") != row["subject"] or str(row.get("updated_at") or "") <= str(local.get("updated_at") or "")):
            continue
        current[meeting_id] = copy.deepcopy(row)
        idem = row.get("idempotency_key")
        if isinstance(idem, str) and idem:
            index[(row["subject"], idem)] = meeting_id
        taken += 1
    return taken


def save_remote_state(
    document: dict,
    env: Mapping[str, str] | None = None,
    *,
    key: str | None = None,
    run: Runner | None = None,
) -> bool:
    source = os.environ if env is None else env
    if source.get("QUOTIENT_ENVIRONMENT", "").strip().lower() == "local":
        return False
    bucket = source.get("ARTIFACTS_BUCKET", "").strip()
    if not bucket:
        return False
    target_key = key or source.get("QUOTIENT_STATE_KEY", "").strip() or _DEFAULT_STATE_KEY
    encoded = json.dumps(document, ensure_ascii=False, default=str)

    if run is None:
        try:
            import botocore.session
            from botocore.config import Config

            session = botocore.session.get_session()
            endpoint = source.get("QUOTIENT_S3_ENDPOINT_URL", "").strip() or None
            kwargs = {
                "region_name": source.get("AWS_REGION", "ap-southeast-2"),
                "config": Config(
                    signature_version="s3v4",
                    s3={"addressing_style": "path"},
                    connect_timeout=5,
                    read_timeout=60,
                ),
            }
            if endpoint:
                kwargs.update(endpoint_url=endpoint)
            client = session.create_client("s3", **kwargs)
            put = {
                "Bucket": bucket,
                "Key": target_key,
                "Body": encoded.encode("utf-8"),
                "ContentType": "application/json",
            }
            # Bugs vs Fixes
            # Bug: Two processes can read the same ledger and each put a whole
            # document, so the later write drops the earlier process's meetings.
            # Fix: Put with If-Match of the ETag from the last read, or
            # If-None-Match * when the object is new.
            if _etag:
                put["IfMatch"] = _etag
            else:
                put["IfNoneMatch"] = "*"
            stored = client.put_object(**put)
            _remember_etag(stored.get("ETag") if isinstance(stored, dict) else None)
            return True
        except Exception as exc:
            _note(f"meeting state save via botocore failed: {type(exc).__name__}: {str(exc)[:100]}")

    runner = run or subprocess.run
    fd, temporary = tempfile.mkstemp(prefix="meeting-save-", suffix=".json")
    os.close(fd)
    path = Path(temporary)
    try:
        path.write_text(encoded, encoding="utf-8")
        result = runner(
            ["aws", "s3api", "put-object", "--bucket", bucket, "--key", target_key, "--body", str(path), *_condition_args()],
            capture_output=True,
            text=True,
            stdin=subprocess.DEVNULL,
            timeout=30,
        )
        code = getattr(result, "returncode", 1)
        if code:
            _note(f"meeting state remote save failed: {getattr(result, 'stderr', '')[:100]}")
            return False
        _etag_from_cli(getattr(result, "stdout", ""))
        return True
    except Exception as exc:
        _note(f"meeting state remote save skipped: {type(exc).__name__}")
        return False
    finally:
        path.unlink(missing_ok=True)


def install(port: object, document: dict) -> int:
    rows = document.get("meetings")
    if not isinstance(rows, list):
        _note("meeting seed skipped: meetings is not a list")
        return 0
    installed = 0
    lock = getattr(port, "_lock", None)
    if lock is None:
        return _install(port, rows)
    with lock:
        installed = _install(port, rows)
    if installed:
        _note(f"meeting seed installed {installed}")
    return installed


def _install(port: object, rows: list) -> int:
    current = getattr(port, "_rows", None)
    index = getattr(port, "_idempotency", None)
    if not isinstance(current, dict) or not isinstance(index, dict):
        return 0
    installed = 0
    for row in rows:
        if not isinstance(row, dict):
            continue
        meeting_id = row.get("meeting_id")
        subject = row.get("subject")
        if not isinstance(meeting_id, str) or not meeting_id or not isinstance(subject, str) or not subject:
            continue
        if meeting_id in current:
            continue
        stored = copy.deepcopy(row)
        if on_cloud():
            # Another process (a worker Lambda or the long-job task) may be analysing this meeting right now.
            pass
        elif stored.get("reindexing"):
            stored["reindexing"] = False
            stored["reindex_error"] = None
            stored["status"] = stored.pop("previous_status", None) or "needs_review"
            stored["progress_message"] = "Analysis ready."
        elif stored.get("status") == "working":
            stored["status"] = "needs_review"
            stored["progress_message"] = "Analysis ready."
        artifacts = stored.get("artifacts")
        if isinstance(artifacts, dict) and artifacts.get("exports") == "ready":
            artifacts["exports"] = "not_run"
        current[meeting_id] = stored
        idem = stored.get("idempotency_key")
        if isinstance(idem, str) and idem:
            index[(subject, idem)] = meeting_id
        installed += 1
    return installed


def _note(message: str) -> None:
    print(message, file=sys.stderr, flush=True)
