# Motivation vs Logic
# Motivation: Blind lenses, the two entailment votes, and Pegasus parts do not
# read one another's prose, but the loop was issuing those calls one at a time.
# Logic: A bounded pool runs the calls and returns results in input order.
# QUOTIENT_WORKERS sets the width (default 10). Sonic sessions stay outside
# this pool because each handoff carries the previous transcript.

from __future__ import annotations

import os
from collections.abc import Callable, Iterable
from concurrent.futures import ThreadPoolExecutor

from errors import AnalysisCancelled


def width() -> int:
    raw = os.environ.get("QUOTIENT_WORKERS", "").strip()
    if raw:
        try:
            return max(1, min(int(raw), 32))
        except ValueError:
            pass
    # Scale appropriately for container environment: don't exhaust 1-2 vCPU tasks
    cores = os.cpu_count() or 2
    return max(2, min(cores * 2, 6))


def map_ordered[T, R](fn: Callable[[T], R], items: Iterable[T], should_stop=None) -> list[R]:
    batch = list(items)
    if len(batch) <= 1:
        results = [fn(item) for item in batch]
        # Bugs vs Fixes
        # Bug: Cancel can land while the last pool item runs, and the collected results are still returned.
        # Fix: Honour the stop flag after those results are in hand and before they leave this function.
        if should_stop is not None and should_stop():
            raise AnalysisCancelled()
        return results
    workers = min(width(), len(batch))
    pool = ThreadPoolExecutor(max_workers=workers, thread_name_prefix="quotient")
    cancelled = False
    try:
        futures = [pool.submit(fn, item) for item in batch]
        results = []
        for future in futures:
            try:
                results.append(future.result())
            except AnalysisCancelled:
                # Bugs vs Fixes
                # Bug: One cancelled worker leaves the pool waiting until every sibling finishes.
                # Fix: Drop queued work and raise immediately. Running siblings still see the stop flag.
                cancelled = True
                pool.shutdown(wait=False, cancel_futures=True)
                raise
        # Bugs vs Fixes
        # Bug: Cancel can land while the last pool item runs, and the collected results are still returned.
        # Fix: Honour the stop flag after those results are in hand and before they leave this function.
        if should_stop is not None and should_stop():
            raise AnalysisCancelled()
        return results
    finally:
        if not cancelled:
            pool.shutdown(wait=True)
