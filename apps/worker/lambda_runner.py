"""AWS Lambda SQS worker handler for on-demand meeting processing."""

from __future__ import annotations

import json
import logging
import os
import sys

logger = logging.getLogger("quotient.worker.lambda")


def start_long_job(meeting_id: str, *, runner=None) -> bool:
    """Hand the analysis to a one-off Fargate task, which has no time limit and stops when it is done.

    Returns False when this deployment has no such task configured, or the task could not be started; the caller
    then runs the analysis in this invocation instead. The image carries the AWS CLI, not boto3, so the task is
    started with the CLI, like every other AWS call the worker makes.
    """
    task_definition = os.environ.get("LONG_JOB_TASK_DEFINITION_ARN", "").strip()
    cluster = os.environ.get("CLUSTER_ARN", "").strip()
    subnets = [item.strip() for item in os.environ.get("LONG_JOB_SUBNET_IDS", "").split(",") if item.strip()]
    group = os.environ.get("LONG_JOB_SECURITY_GROUP_ID", "").strip()
    if not (task_definition and cluster and subnets and group):
        return False
    request = {
        "cluster": cluster,
        "taskDefinition": task_definition,
        "launchType": "FARGATE",
        "count": 1,
        # No NAT gateway: the task is in a public subnet and needs its own address to reach the model APIs.
        "networkConfiguration": {"awsvpcConfiguration": {"subnets": subnets, "securityGroups": [group], "assignPublicIp": "ENABLED"}},
        "overrides": {
            "containerOverrides": [
                {
                    "name": "Worker",
                    "command": ["python", "apps/worker/task_runner.py"],
                    "environment": [{"name": "MEETING_ID", "value": meeting_id}],
                }
            ]
        },
        "startedBy": "quotient-long-job",
    }
    try:
        result = (runner or _aws_run_task)(request)
    except Exception as exc:
        print(f"long-job start failed for meeting {meeting_id}: {type(exc).__name__}", file=sys.stderr, flush=True)
        return False
    if result.get("failures") or not result.get("tasks"):
        print(f"long-job start refused for meeting {meeting_id}: {str(result.get('failures'))[:200]}", file=sys.stderr, flush=True)
        return False
    return True


def _aws_run_task(request: dict) -> dict:
    import subprocess

    done = subprocess.run(
        ["aws", "ecs", "run-task", "--cli-input-json", json.dumps(request), "--output", "json"],
        capture_output=True,
        text=True,
        stdin=subprocess.DEVNULL,
        timeout=60,
    )
    if done.returncode != 0:
        raise RuntimeError(f"aws ecs run-task exited {done.returncode}: {done.stderr.strip()[:200]}")
    return json.loads(done.stdout or "{}")


def handler(event: dict, context: object) -> dict:
    from quotient.worker.port import load_worker_port

    port = load_worker_port()
    records = event.get("Records") or []
    processed = 0

    for record in records:
        body_raw = record.get("body") or "{}"
        try:
            payload = json.loads(body_raw)
        except json.JSONDecodeError:
            payload = {"meeting_id": body_raw.strip()}

        meeting_id = payload.get("meeting_id")
        if not meeting_id:
            logger.warning("Record missing meeting_id: %s", body_raw)
            continue

        # Bugs vs Fixes
        # Bug: The handler acknowledged SQS as soon as RunTask succeeded. A Fargate
        # task that started before the meeting row was visible could exit, and the
        # queue message was already gone.
        # Fix: Wait until the stored row is visible, and raise if it never appears
        # so SQS retries instead of acknowledging a missing meeting.
        from task_runner import wait_for_meeting

        if not wait_for_meeting(port, str(meeting_id)):
            raise RuntimeError(f"meeting {meeting_id} is missing from storage")

        if start_long_job(str(meeting_id)):
            print(f"on-demand worker handed meeting {meeting_id} to a long-job task", file=sys.stderr, flush=True)
            processed += 1
            continue
        print(f"on-demand worker starting analysis for meeting {meeting_id}", file=sys.stderr, flush=True)
        try:
            from task_runner import wait_for_meeting

            wait_for_meeting(port, str(meeting_id), attempts=5)
            port._analyze(meeting_id)
            processed += 1
            from task_runner import report_analysis

            report_analysis(port, str(meeting_id), worker="on-demand worker")
        except Exception as exc:
            print(f"on-demand worker failed for meeting {meeting_id}: {exc}", file=sys.stderr, flush=True)
            raise
        finally:
            # Bugs vs Fixes
            # Bug: The finished meeting row was only queued for a background S3
            # put. The handler returned and Lambda froze that thread, so the
            # API kept reading the queued copy from submit.
            # Fix: Drain the put before this invocation ends.
            flush = getattr(port, "flush_storage", None)
            if callable(flush):
                flush()

    return {"status": "ok", "processed": processed}
