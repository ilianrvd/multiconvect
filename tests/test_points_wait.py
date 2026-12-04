"""Tests for find_latest_run waiting in tools/points_run.py. Run: python tests/test_points_wait.py (or pytest)."""
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
import points_run as pr  # noqa: E402

T0 = datetime(2026, 12, 3, 16, 59, tzinfo=timezone.utc)      # 12z + ~5 h


class Clock:
    def __init__(self, now):
        self.now, self.slept = now, 0

    def __call__(self):
        return self.now

    def sleep(self, sec):
        self.slept += sec
        self.now += timedelta(seconds=sec)


def run(monkeypatch_complete, wait_min, now=T0):
    c = Clock(now)
    pr.run_complete = lambda d, h, f: monkeypatch_complete(d, h, c)
    got = pr.find_latest_run(30, now=now, wait_min=wait_min, sleep=c.sleep, clock=c)
    return got, c.slept


def test_no_wait_by_default_falls_back():
    got, slept = run(lambda d, h, c: h == 6 and d == "2026-12-03", 0)
    assert got == ("2026-12-03", 6) and slept == 0


def test_waits_until_newest_run_appears():
    ready = T0 + timedelta(minutes=35)
    got, slept = run(lambda d, h, c: h == 12 and c.now >= ready or h == 6, 90)
    assert got == ("2026-12-03", 12) and slept == 35 * 60       # polls every 5 min


def test_gives_up_after_wait_and_falls_back():
    got, slept = run(lambda d, h, c: h == 6, 90)
    assert got == ("2026-12-03", 6) and 85 * 60 <= slept <= 90 * 60


def test_young_run_is_not_waited_for():
    now = datetime(2026, 12, 3, 12, 30, tzinfo=timezone.utc)    # 12z is only 30 min old
    got, slept = run(lambda d, h, c: h == 6, 90, now=now)
    assert got == ("2026-12-03", 6) and slept == 0


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
