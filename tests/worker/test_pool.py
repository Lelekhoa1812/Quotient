import time

import pytest
from errors import AnalysisCancelled
from loop.pool import map_ordered


def test_a_cancelled_worker_does_not_wait_for_its_siblings():
    def boom():
        time.sleep(0.1)
        raise AnalysisCancelled()

    def slow():
        time.sleep(2)
        return "slow"

    started = time.monotonic()
    with pytest.raises(AnalysisCancelled):
        map_ordered(lambda fn: fn(), (boom, slow))
    assert time.monotonic() - started < 1.0


def test_map_ordered_keeps_input_order():
    assert map_ordered(lambda n: n * 2, (3, 1, 2)) == [6, 2, 4]


def test_map_ordered_still_honours_cancel():
    stopped = {"now": False}

    def last(n):
        if n == 2:
            stopped["now"] = True
        return n

    with pytest.raises(AnalysisCancelled):
        map_ordered(last, (1, 2), should_stop=lambda: stopped["now"])
