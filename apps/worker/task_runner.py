# Motivation vs Logic
# Motivation: A Lambda stops after 15 minutes, and a transcript or recording of a real meeting takes longer to
# analyse. The analysis has to run somewhere with no time limit that costs nothing while idle.
# Logic: The Lambda that reads the work queue starts this module as a one-off Fargate task (ECS RunTask) with
# MEETING_ID set. It runs the same analysis the Lambda would, writes the finished meeting to storage, and exits,
# so nothing stays running between meetings. An error that escapes the analysis marks the meeting failed
# instead of leaving it "working" forever.

from __future__ import annotations

import json
import os
import sys
import time


def requeue_meeting(meeting_id: str) -> None:
    """Put the meeting back on the work queue when this task never saw the stored row.

    Bugs vs Fixes
    Bug: The Lambda acknowledges SQS as soon as RunTask succeeds, so a Fargate task that
    starts before the meeting row is visible exits and the meeting stays queued forever.
    Fix: Re-send the meeting id to WORK_QUEUE_URL so another task can pick it up.
    """
    queue_url = os.environ.get("WORK_QUEUE_URL", "").strip()
    if not queue_url:
        return
    try:
        import botocore.session
        from bedrock.wire import iam_credentials

        session = botocore.session.get_session()
        creds = iam_credentials()
        kwargs = {"region_name": os.environ.get("AWS_REGION") or "ap-southeast-2"}
        if creds is not None:
            kwargs["aws_access_key_id"] = creds.access_key
            kwargs["aws_secret_access_key"] = creds.secret_key
            kwargs["aws_session_token"] = creds.token
        sqs = session.create_client("sqs", **kwargs)
        sqs.send_message(QueueUrl=queue_url, MessageBody=json.dumps({"meeting_id": meeting_id}))
        print(f"long-job worker requeued meeting {meeting_id}", file=sys.stderr, flush=True)
    except Exception as exc:
        print(f"long-job worker could not requeue meeting {meeting_id}: {type(exc).__name__}", file=sys.stderr, flush=True)


def _sync_meeting(port, meeting_id: str) -> None:
    port._last_remote_sync = 0.0  # ask again now, not at the next throttle window
    sync = getattr(port, "_sync_remote", None)
    if callable(sync):
        sync(meeting_id)


def wait_for_meeting(port, meeting_id: str, *, attempts: int = 10, pause: float = 3.0) -> bool:
    """Wait for the stored meeting to reach this process (its API instance saves it in the background)."""
    for attempt in range(attempts):
        if port._rows.get(meeting_id) is not None:
            return True
        # Bugs vs Fixes
        # Bug: The wait only looks at the local row map, so a cancelled meeting already stored remotely is ignored until the pause ends.
        # Fix: Sync the stored meeting before waiting, and again during the pause, then return as soon as the row appears.
        _sync_meeting(port, meeting_id)
        if port._rows.get(meeting_id) is not None:
            return True
        if attempt == attempts - 1:
            break
        remaining = pause
        since_sync = 0.0
        while remaining > 0:
            if port._rows.get(meeting_id) is not None:
                return True
            step = min(0.05, remaining)
            time.sleep(step)
            remaining -= step
            since_sync += step
            if since_sync >= 0.2:
                _sync_meeting(port, meeting_id)
                since_sync = 0.0
        _sync_meeting(port, meeting_id)
    return port._rows.get(meeting_id) is not None


def report_analysis(port, meeting_id: str, *, worker: str) -> None:
    # Bugs vs Fixes
    # Bug: _analyze records a cancel or a failure and returns, so the runner still logs the analysis as completed.
    # Fix: Read the stored status and name a cancel or a failure instead of claiming the analysis finished.
    rows = getattr(port, "_rows", None)
    row = rows.get(meeting_id) if isinstance(rows, dict) else None
    status = str(row.get("status") or "") if isinstance(row, dict) else ""
    if status in {"ready", "needs_review"}:
        print(f"{worker} completed analysis for meeting {meeting_id}", file=sys.stderr, flush=True)
        return
    if status == "cancelled":
        print(f"{worker} stopped analysis for meeting {meeting_id}: cancelled", file=sys.stderr, flush=True)
        return
    if status == "failed":
        print(f"{worker} stopped analysis for meeting {meeting_id}: failed", file=sys.stderr, flush=True)
        return
    print(f"{worker} stopped analysis for meeting {meeting_id}", file=sys.stderr, flush=True)


def main() -> int:
    meeting_id = os.environ.get("MEETING_ID", "").strip()
    if not meeting_id:
        print("task runner: MEETING_ID is not set", file=sys.stderr, flush=True)
        return 2
    from quotient.worker.port import load_worker_port

    port = load_worker_port()
    print(f"long-job worker starting analysis for meeting {meeting_id}", file=sys.stderr, flush=True)
    code = 0
    try:
        if not wait_for_meeting(port, meeting_id):
            print(f"long-job worker could not find meeting {meeting_id}", file=sys.stderr, flush=True)
            requeue_meeting(meeting_id)
            return 3
        port._analyze(meeting_id)
        report_analysis(port, meeting_id, worker="long-job worker")
    except Exception as exc:  # _analyze records its own failures; this is for anything outside it
        print(f"long-job worker failed for meeting {meeting_id}: {type(exc).__name__}", file=sys.stderr, flush=True)
        fail = getattr(port, "_fail", None)
        if callable(fail):
            # Bugs vs Fixes
            # Bug: A crash outside _analyze always stored the generic retry sentence, even when the cause was missing model access.
            # Fix: Map the exception through the same public failure sentences the analysis path already uses.
            from quotient.port import _public_failure

            fail(meeting_id, _public_failure(exc))
        code = 1
    finally:
        flush = getattr(port, "flush_storage", None)
        if callable(flush):
            flush()
    return code


if __name__ == "__main__":
    sys.exit(main())
