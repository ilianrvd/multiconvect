"""Tests for tools/lbsf_publish.py (no network). Run: python tests/test_lbsf_publish.py (or pytest)."""
import io
import json
import sys
import tempfile
from datetime import date, datetime, timezone
from pathlib import Path

import docx

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
import lbsf_publish as lp  # noqa: E402
import lbsf_series as ls  # noqa: E402
import lbsf_table as lt  # noqa: E402

FIXTURE = ROOT / "tests" / "data" / "lbsf_series_20261202.json"
ISSUE = date(2026, 12, 2)
RUN = datetime(2026, 12, 2, 0, tzinfo=timezone.utc)
NAME = "k3v9x2m7q1a8"


def prev_json(issue="2026-12-02", run="2026-12-02T00:00:00Z", schema=lt.SCHEMA):
    return json.dumps({"schema": schema, "issue_date": issue, "run": run}).encode()


def fetcher(files):
    calls = []

    def f(url):
        calls.append(url)
        return files.get(url.rsplit("/", 1)[1])
    f.calls = calls
    return f


class Maker:
    def __init__(self, fail=False):
        self.calls, self.fail = 0, fail

    def __call__(self, issue, run_dt):
        self.calls += 1
        if self.fail:
            raise RuntimeError("series incomplete")
        return b'{"new":1}', b"NEWDOCX"


def test_valid_name():
    assert lp.valid_name("k3v9x2m7q1a8") and lp.valid_name("A-b_c" * 4)
    for bad in ("", None, "short", "has space 12345", "../etc/passwd1", "a" * 65, "abcdefghijkl_state", "ключ" * 5):
        assert not lp.valid_name(bad), bad


def test_choose_name():
    assert lp.valid_name(lp.DEFAULT_NAME)
    assert lp.choose_name("k3v9x2m7q1a8") == ("k3v9x2m7q1a8", "LBSF_NAME")
    assert lp.choose_name("  k3v9x2m7q1a8\n")[0] == "k3v9x2m7q1a8"
    for bad in (None, "", "   ", "short", "has space 12345", "abcdefghijkl_state"):
        name, source = lp.choose_name(bad)
        assert name == lp.DEFAULT_NAME and source.startswith("default"), bad
    assert "k3v9" not in lp.choose_name("k3v9 x2m7q1a8")[1]          # the source text never contains the value


def test_is_current():
    assert lp.is_current(json.loads(prev_json()), ISSUE, RUN)
    assert not lp.is_current(json.loads(prev_json(issue="2026-12-01")), ISSUE, RUN)             # yesterday's table
    assert not lp.is_current(json.loads(prev_json(run="2026-12-01T18:00:00Z")), ISSUE, RUN)      # an older run
    assert not lp.is_current(json.loads(prev_json(schema="x/1.0")), ISSUE, RUN)
    assert not lp.is_current(None, ISSUE, RUN)


def test_carried_when_current():
    out, mk = Path(tempfile.mkdtemp()), Maker()
    how = lp.publish(NAME, out, ISSUE, RUN, fetcher({f"{NAME}.json": prev_json(), f"{NAME}.docx": b"OLDDOCX"}), mk)
    assert how == "carried" and mk.calls == 0
    assert (out / f"{NAME}.docx").read_bytes() == b"OLDDOCX" and (out / f"{NAME}.json").read_bytes() == prev_json()


def test_generated_when_nothing_published():
    out, mk = Path(tempfile.mkdtemp()), Maker()
    assert lp.publish(NAME, out, ISSUE, RUN, fetcher({}), mk) == "generated" and mk.calls == 1
    assert (out / f"{NAME}.docx").read_bytes() == b"NEWDOCX"


def test_generated_for_new_day_and_old_files_not_kept():
    out, mk = Path(tempfile.mkdtemp()), Maker()
    files = {f"{NAME}.json": prev_json(issue="2026-12-01", run="2026-12-01T00:00:00Z"), f"{NAME}.docx": b"OLDDOCX"}
    assert lp.publish(NAME, out, ISSUE, RUN, fetcher(files), mk) == "generated"
    assert (out / f"{NAME}.docx").read_bytes() == b"NEWDOCX"


def test_generated_when_docx_is_missing_or_json_unreadable():
    out, mk = Path(tempfile.mkdtemp()), Maker()
    assert lp.publish(NAME, out, ISSUE, RUN, fetcher({f"{NAME}.json": prev_json()}), mk) == "generated"
    assert lp.publish(NAME, out, ISSUE, RUN, fetcher({f"{NAME}.json": b"<html>"}), mk) == "generated"


def test_failure_writes_nothing_stale():
    out = Path(tempfile.mkdtemp())
    files = {f"{NAME}.json": prev_json(issue="2026-12-01", run="2026-12-01T00:00:00Z"), f"{NAME}.docx": b"OLDDOCX"}
    try:
        lp.publish(NAME, out, ISSUE, RUN, fetcher(files), Maker(fail=True))
    except RuntimeError:
        pass
    else:
        raise AssertionError("expected RuntimeError")
    assert list(out.iterdir()) == []                    # yesterday's table is not published as today's


def test_urls_use_the_hidden_name_under_sigwx():
    f = fetcher({})
    lp.publish(NAME, tempfile.mkdtemp(), ISSUE, RUN, f, Maker())
    assert f.calls == [f"https://ilianrvd.github.io/multiconvect/sigwx/{NAME}.json"]


def test_generate_builds_real_files_from_a_series():
    series = json.loads(FIXTURE.read_text(encoding="utf-8"))
    real = ls.make_series
    ls.make_series = lambda issue, run_dt, pid, data: (series, set(), set())
    try:
        j, d = lp.generate(ISSUE, RUN)
    finally:
        ls.make_series = real
    t = json.loads(j)
    assert t["schema"] == lt.SCHEMA and t["issue_date"] == "2026-12-02" and len(t["days"]) == 3
    doc = docx.Document(io.BytesIO(d))
    assert doc.tables[0].rows[1].cells[2].text == "-6/-1"


def test_generate_refuses_an_incomplete_series():
    series = json.loads(FIXTURE.read_text(encoding="utf-8"))
    real = ls.make_series
    ls.make_series = lambda issue, run_dt, pid, data: (series, {"t_2m"}, set())
    try:
        lp.generate(ISSUE, RUN)
    except RuntimeError as e:
        assert "incomplete" in str(e)
    else:
        raise AssertionError("expected RuntimeError")
    finally:
        ls.make_series = real


if __name__ == "__main__":
    for n, f in list(globals().items()):
        if n.startswith("test_"):
            f()
            print("ok", n)
