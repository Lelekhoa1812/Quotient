import base64
import json
from pathlib import Path

from errors import SchemaRejected
from registry.load import Registry
from visual import frames
from visual.frames import FrameReader, frame_times, merge_readings


def reading(shown=False, kind="ui", title="", text="", details="", people=()):
    return {"screen": {"shown": shown, "kind": kind, "title": title, "text": text, "details": details},
            "people": [{"name": n, "speaking": s, "cue": "highlight"} for n, s in people]}


def test_frame_times_are_even_and_bounded():
    times, interval = frame_times(600_000)
    assert interval == 8000 and len(times) == 75 and times[0] == 4000 and times[-1] < 600_000
    long_times, long_interval = frame_times(3_308_000)
    assert len(long_times) <= 160 and long_interval > 8000
    assert frame_times(0) == ([], 8000)


def test_a_repeated_screen_is_one_entry_and_a_new_one_starts_another():
    dash = reading(True, "ui", "Dashboard", "Sales This Week $184,750 Purchases $96,320", "four cards")
    nearly = reading(True, "ui", "Dashboard", "Sales This Week $184,750 Purchases $96,320 ", "four cards, one hovered")
    other = reading(True, "ui", "Contacts", "Name Email Phone Status", "a table")
    readings = [(4000, dash), (12000, nearly), (20000, reading()), (28000, other), (36000, other)]
    screens, _ = merge_readings(readings, 8000, 40_000, "m")
    assert [(s.title, s.start_ms, s.end_ms) for s in screens] == [("Dashboard", 0, 16000), ("Contacts", 24000, 40_000)]


def test_names_become_sightings_with_the_speaking_mark_and_placeholders_are_dropped():
    r = reading(people=[("Ly Ho | Tomsoft", True), ("Jett Van ...", False), ("John Doe", True), ("Presenter", True), ("  ", True)])
    _, sightings = merge_readings([(4000, r)], 8000, 10_000, "m")
    assert [(s.name, s.speaking, s.start_ms, s.end_ms) for s in sightings] == [("Ly Ho | Tomsoft", True, 0, 8000), ("Jett Van ...", False, 0, 8000)]


def test_cancelling_stops_the_frame_reader_instead_of_skipping_the_rest(monkeypatch):
    import pytest
    from errors import AnalysisCancelled

    def fake_extract(path, at, dest, **_kwargs):
        dest.write_bytes(b"jpeg")
        return dest

    monkeypatch.setattr(frames, "extract_frame", fake_extract)
    calls = {"n": 0}

    class Transport:
        def respond(self, request):
            calls["n"] += 1
            return {"output_text": json.dumps(reading(True, "slide", "Plan", "Q3 goals"))}

    monkeypatch.setenv("QUOTIENT_WORKERS", "1")
    reader = FrameReader(Registry(), Transport(), model="m", fallback=None, region="r", cap=1)
    with pytest.raises(AnalysisCancelled):
        reader.read_frames(Path("x.mp4"), 24_000, should_stop=lambda: calls["n"] >= 1)
    assert calls["n"] == 1


def test_cancelling_does_not_wait_for_the_frame_call_already_in_flight(monkeypatch):
    import time

    import pytest
    from errors import AnalysisCancelled

    def fake_extract(path, at, dest, **_kwargs):
        dest.write_bytes(b"jpeg")
        return dest

    monkeypatch.setattr(frames, "extract_frame", fake_extract)
    started = {"at": 0.0}

    class Transport:
        def respond(self, request, should_stop=None):
            started["at"] = time.monotonic()
            deadline = time.monotonic() + 2
            while time.monotonic() < deadline:
                if should_stop is not None and should_stop():
                    raise AnalysisCancelled()
                time.sleep(0.05)
            return {"output_text": json.dumps(reading(True, "slide", "Plan", "Q3 goals"))}

    monkeypatch.setenv("QUOTIENT_WORKERS", "1")
    reader = FrameReader(Registry(), Transport(), model="m", fallback=None, region="r", cap=1)
    began = time.monotonic()
    with pytest.raises(AnalysisCancelled):
        reader.read_frames(
            Path("x.mp4"),
            16_000,
            should_stop=lambda: started["at"] > 0 and time.monotonic() - started["at"] > 0.2,
        )
    assert time.monotonic() - began < 1.0


def test_reader_skips_a_frame_it_cannot_read_and_counts_it(monkeypatch, tmp_path):
    calls = []

    def fake_extract(path, at, dest, **_kwargs):
        dest.write_bytes(b"jpeg")
        return dest

    monkeypatch.setattr(frames, "extract_frame", fake_extract)
    answers = {4000: json.dumps(reading(True, "slide", "Plan", "Q3 goals")), 12000: "not json"}

    class Transport:
        def respond(self, request):
            content = request["input"][1]["content"][0]
            assert content["type"] == "input_image" and content["image_url"].startswith("data:image/jpeg;base64,")
            assert request["text"]["format"]["type"] == "json_schema"
            # Bugs vs Fixes
            # Bug: Frame requests omit thinking, so NIM Super VL keeps thinking on even though the SLM plan turns it off.
            # Fix: Require thinking False on every frame request.
            assert request.get("thinking") is False
            calls.append(request)
            return {"output_text": answers[4000] if len(calls) == 1 else answers[12000]}

    monkeypatch.setenv("QUOTIENT_WORKERS", "1")
    reader = FrameReader(Registry(), Transport(), model="m", fallback=None, region="r", cap=1)
    screens, sightings, failed = reader.read(Path("x.mp4"), 16_000, "mid")
    assert failed == 1 and len(screens) == 1 and screens[0].text == "Q3 goals" and sightings == []


def test_missing_frame_model_access_is_not_skipped_as_an_unread_frame(monkeypatch):
    import pytest
    from errors import NotInvocable

    def fake_extract(path, at, dest, **_kwargs):
        dest.write_bytes(b"jpeg")
        return dest

    monkeypatch.setattr(frames, "extract_frame", fake_extract)

    class Denied:
        def respond(self, request):
            del request
            raise NotInvocable("m", "AccessDeniedException")

    monkeypatch.setenv("QUOTIENT_WORKERS", "1")
    reader = FrameReader(Registry(), Denied(), model="m", fallback=None, region="r", cap=1)
    with pytest.raises(NotInvocable):
        reader.read(Path("x.mp4"), 16_000, "mid")


def test_the_same_page_read_differently_each_time_is_one_screen_and_the_cleanest_reading_wins():
    base = "Sales orders FoodFlow TEST STAGING Home Sales Purchasing Inventory Production Dispatch Accounting Reports Admin Order Customer Delivery Status Total"
    a = reading(True, "ui", "Sales orders", "https://staging.vfoodflow.com.au/sales/orders " + base + " [unreadable] [unreadable]", "list")
    b = reading(True, "ui", "Sales orders", "https://staging.xfoodflow.com/sales/orders?page=1 " + base, "list, one row selected")
    c = reading(True, "ui", "Roles", "FoodFlow Roles Permissions View Manage Allow Admin Sales Purchasing", "a roles page")
    screens, _ = merge_readings([(4000, a), (12000, b), (20000, c)], 8000, 24_000, "m")
    assert [s.title for s in screens] == ["Sales orders", "Roles"]
    assert "[unreadable]" not in screens[0].text  # the cleaner of the two readings is kept
    assert screens[0].start_ms == 0 and screens[0].end_ms == 16_000


def test_two_different_pages_with_the_same_chrome_stay_apart():
    chrome = "FoodFlow TEST STAGING Home Sales Purchasing Inventory Production Dispatch Accounting Reports Admin"
    one = reading(True, "ui", "Sales orders", chrome + " Order Customer Delivery", "")
    two = reading(True, "ui", "Purchase orders", chrome + " Supplier Expected Receipt", "")
    screens, _ = merge_readings([(4000, one), (12000, two)], 8000, 16_000, "m")
    assert len(screens) == 2


def test_merge_readings_still_honours_cancel():
    import pytest

    from errors import AnalysisCancelled

    dash = reading(True, "ui", "Dashboard", "Sales This Week", "four cards")
    with pytest.raises(AnalysisCancelled):
        merge_readings([(4000, dash)], 8000, 10_000, "m", should_stop=lambda: True)


def test_a_frame_scan_still_honours_cancel(monkeypatch):
    import pytest
    from errors import AnalysisCancelled

    def fake_extract(path, at, dest, **_kwargs):
        dest.write_bytes(b"jpeg")
        return dest

    monkeypatch.setattr(frames, "extract_frame", fake_extract)
    calls = {"n": 0}

    class Transport:
        def respond(self, request):
            calls["n"] += 1
            return {"output_text": json.dumps(reading(True, "slide", "Plan", "Q3 goals"))}

    monkeypatch.setenv("QUOTIENT_WORKERS", "1")
    reader = FrameReader(Registry(), Transport(), model="m", fallback=None, region="r", cap=1)
    with pytest.raises(AnalysisCancelled):
        reader.read_frames(Path("x.mp4"), 8000, should_stop=lambda: calls["n"] >= 1)


def test_a_frame_jpeg_read_still_honours_cancel(monkeypatch):
    import pytest
    from errors import AnalysisCancelled

    def fake_extract(path, at, dest, **_kwargs):
        dest.write_bytes(b"jpeg")
        return dest

    monkeypatch.setattr(frames, "extract_frame", fake_extract)
    stop = {"on": False}
    original = Path.read_bytes

    def read_and_stop(self):
        data = original(self)
        if self.suffix == ".jpg":
            stop["on"] = True
        return data

    monkeypatch.setattr(Path, "read_bytes", read_and_stop)
    calls = {"n": 0}

    class Transport:
        def respond(self, request):
            calls["n"] += 1
            return {"output_text": json.dumps(reading(True, "slide", "Plan", "Q3 goals"))}

    monkeypatch.setenv("QUOTIENT_WORKERS", "1")
    reader = FrameReader(Registry(), Transport(), model="m", fallback=None, region="r", cap=1)
    with pytest.raises(AnalysisCancelled):
        reader.read_frames(Path("x.mp4"), 8000, should_stop=lambda: stop["on"])
    assert calls["n"] == 0


def _scripted_reader(monkeypatch, screen_at, signature_at=lambda at: None):
    """A reader whose frame at time `at` shows screen_at(at); returns it with the list of times it was asked about."""
    asked: list[int] = []

    def fake_extract(path, at, dest, **_kwargs):
        dest.write_bytes(str(at).encode())
        return dest

    class Transport:
        def respond(self, request):
            at = int(base64.b64decode(request["input"][1]["content"][0]["image_url"].split(",", 1)[1]))
            asked.append(at)
            return {"output_text": json.dumps(screen_at(at))}

    monkeypatch.setattr(frames, "extract_frame", fake_extract)
    monkeypatch.setattr(frames, "picture_signature", lambda picture, **_kwargs: signature_at(int(picture.read_bytes())))
    monkeypatch.setenv("QUOTIENT_WORKERS", "1")
    return FrameReader(Registry(), Transport(), model="m", fallback=None, region="r", cap=1), asked


def test_an_unchanged_long_recording_costs_no_reads_past_the_even_ones(monkeypatch):
    plan = reading(True, "slide", "Plan", "Q3 goals")
    reader, asked = _scripted_reader(monkeypatch, lambda at: plan)
    readings, interval, failed = reader.read_frames(Path("x.mp4"), 3_300_000)
    assert len(asked) == len(readings) == 160 and failed == 0 and interval == 20_625


def test_extra_reads_go_where_the_screen_changed_until_the_change_is_pinned_down(monkeypatch):
    changed_at = 1_000_000
    reader, asked = _scripted_reader(
        monkeypatch,
        lambda at: reading(True, "slide", "Plan", "Q3 goals") if at < changed_at else reading(True, "ui", "Contacts", "Name Email Phone"),
    )
    readings, interval, _ = reader.read_frames(Path("x.mp4"), 3_300_000)
    assert 160 < len(asked) <= 164
    screens, _ = merge_readings(readings, interval, 3_300_000, "m")
    assert [s.title for s in screens] == ["Plan", "Contacts"]
    assert abs(screens[1].start_ms - changed_at) <= 8000 and screens[0].end_ms <= screens[1].start_ms


def test_the_reads_of_a_recording_that_never_stops_changing_stay_within_the_cap(monkeypatch):
    reader, asked = _scripted_reader(monkeypatch, lambda at: reading(True, "slide", f"Page {at}", f"words{at} more{at} text{at}"))
    reader.read_frames(Path("x.mp4"), 3_300_000)
    assert len(asked) == len(set(asked)) == frames.MAX_FRAMES == 300


def test_a_repeated_picture_is_read_once_and_stands_for_each_of_its_times(monkeypatch):
    plan = reading(True, "slide", "Plan", "Q3 goals", people=[("Ly Ho", True)])
    still, moved = bytes(100), bytes([255]) * 100
    reader, asked = _scripted_reader(monkeypatch, lambda at: plan, lambda at: still if at < 16_000 else moved)
    readings, _, failed = reader.read_frames(Path("x.mp4"), 32_000)
    assert asked == [4000, 20000] and [at for at, _ in readings] == [4000, 12000, 20000, 28000] and failed == 0


def test_only_a_near_exact_repeat_counts_as_the_same_picture():
    size = frames.SIGNATURE_WIDTH * frames.SIGNATURE_HEIGHT
    still = bytes(size)
    noise = bytes([10]) * size
    mark = bytes([200]) * 120 + bytes(size - 120)  # a speaking border moving to another tile
    assert frames.same_picture(still, still) and frames.same_picture(still, noise)
    assert not frames.same_picture(still, mark)
    assert not frames.same_picture(still, None)
