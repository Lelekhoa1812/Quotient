# Motivation vs Logic
# Motivation: ffmpeg and ffprobe can run for a long recording. A cancelled meeting must not wait for that process to finish.
# Logic: Start the command in its own process group, poll the stop flag, and kill the group when the meeting is cancelled or the timeout expires.

from __future__ import annotations

import os
import signal
import subprocess
import time


def _kill_group(process) -> None:
    if process is None:
        return
    try:
        os.killpg(process.pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError, OSError):
        pass
    try:
        process.communicate(timeout=5)
    except Exception:
        pass


def run(args, *, timeout, should_stop=None, capture_output=True, text=False, check=False, env=None, stdin=None):
    process = None
    try:
        process = subprocess.Popen(
            args,
            stdout=subprocess.PIPE if capture_output else None,
            stderr=subprocess.PIPE if capture_output else None,
            stdin=subprocess.DEVNULL if stdin is None else stdin,
            text=text,
            env=env,
            start_new_session=True,
        )
        deadline = time.monotonic() + timeout
        while True:
            # Bugs vs Fixes
            # Bug: A cancelled meeting waits for ffmpeg or ffprobe to finish, so stop does not land until the media step ends.
            # Fix: Poll the process and kill its group as soon as the meeting is cancelled.
            if should_stop is not None and should_stop():
                from errors import AnalysisCancelled

                _kill_group(process)
                raise AnalysisCancelled()
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                _kill_group(process)
                raise subprocess.TimeoutExpired(args, timeout)
            try:
                stdout, stderr = process.communicate(timeout=min(0.2, remaining))
                break
            except subprocess.TimeoutExpired:
                continue
        completed = subprocess.CompletedProcess(args, process.returncode, stdout, stderr)
    except OSError:
        raise
    if check and completed.returncode != 0:
        raise subprocess.CalledProcessError(completed.returncode, args, output=completed.stdout, stderr=completed.stderr)
    return completed
