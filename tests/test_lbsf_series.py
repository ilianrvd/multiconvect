"""Tests for tools/lbsf_series.py (no network, no GRIB). Run: python tests/test_lbsf_series.py (or pytest)."""
import sys
from datetime import date, datetime, timezone
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
import lbsf_series as ls  # noqa: E402

UTC = timezone.utc


def dt(y, m, d, h=0):
    return datetime(y, m, d, h, tzinfo=UTC)


def test_window_winter():
    s, e = ls.window_utc(date(2026, 12, 2))
    assert s == dt(2026, 12, 2, 10) and e == dt(2026, 12, 4, 22)     # 12:00 and 24:00 local, UTC+2
    assert (e - s).total_seconds() == 60 * 3600


def test_window_summer():
    s, e = ls.window_utc(date(2026, 7, 10))
    assert s == dt(2026, 7, 10, 9) and e == dt(2026, 7, 12, 21)      # UTC+3


def test_window_dst_start_is_59_hours():
    s, e = ls.window_utc(date(2027, 3, 27))                           # clocks forward on 2027-03-28
    assert s == dt(2027, 3, 27, 10) and e == dt(2027, 3, 29, 21)
    assert (e - s).total_seconds() == 59 * 3600


def test_window_dst_end_is_61_hours():
    s, e = ls.window_utc(date(2026, 10, 24))                          # clocks back on 2026-10-25
    assert s == dt(2026, 10, 24, 9) and e == dt(2026, 10, 26, 22)
    assert (e - s).total_seconds() == 61 * 3600


def test_leads_00z_winter():
    s, e = ls.window_utc(date(2026, 12, 2))
    leads = ls.leads_for(dt(2026, 12, 2, 0), s, e)
    assert leads[0] == 10 and leads[-1] == 70 and len(leads) == 61


def test_leads_before_run_raises():
    s, e = ls.window_utc(date(2026, 12, 2))
    try:
        ls.leads_for(dt(2026, 12, 2, 12), s, e)
    except ValueError:
        return
    raise AssertionError("expected ValueError")


def test_pick_run_prefers_00z():
    seen = []
    ok = ls.pick_run(date(2026, 12, 2), lambda r, last: seen.append((r, last)) or True)
    assert ok == dt(2026, 12, 2, 0) and seen == [(dt(2026, 12, 2, 0), 70)]


def test_pick_run_falls_back_to_previous_evening_run():
    ok = ls.pick_run(date(2026, 12, 2), lambda r, last: r == dt(2026, 12, 1, 18))
    assert ok == dt(2026, 12, 1, 18)


def test_pick_run_skips_runs_past_hourly_range():
    # 12z of the previous day would need f082 (3-hourly there), so it is never offered
    asked = []
    try:
        ls.pick_run(date(2026, 12, 2), lambda r, last: asked.append(r) or False)
    except RuntimeError:
        pass
    assert dt(2026, 12, 1, 12) not in asked and dt(2026, 12, 1, 18) in asked


def grid():
    lat = np.array([42.0, 42.5, 43.0])
    lon = np.array([23.0, 23.5, 24.0])
    vals = np.array([[0., 1., 2.], [10., 11., 12.], [20., 21., 22.]])
    return vals, lat, lon


def test_nearest_does_not_interpolate_codes():
    v, la, lo = grid()
    assert ls.nearest(v, la, lo, 42.6, 23.4) == 11.0               # not an average of 4 cells
    assert np.isnan(ls.nearest(v, la, lo, 50.0, 23.4))


def test_fog_shares_weights():
    lat, lon = np.arange(4, dtype=float), np.arange(4, dtype=float)
    w = np.zeros((4, 4))
    assert ls.fog_shares(w, lat, lon, 1.0, 1.0) == (0.0, 0.0)
    w[1, 1] = 45                                        # centre cell: 4/16
    assert ls.fog_shares(w, lat, lon, 1.2, 0.9) == (0.25, 0.0)
    w[1, 2] = 48; w[0, 0] = 45                          # edge 2/16 (rime) and corner 1/16
    assert ls.fog_shares(w, lat, lon, 1.0, 1.0) == (0.4375, 0.125)
    w[:] = 45
    assert ls.fog_shares(w, lat, lon, 1.0, 1.0) == (1.0, 0.0)


def test_fog_shares_edges_and_nan():
    lat, lon = np.arange(3, dtype=float), np.arange(3, dtype=float)
    w = np.full((3, 3), 45.0)
    # point in the corner: only 4 cells exist (4+2+2+1 = 9), all fog -> renormalised to 1
    assert ls.fog_shares(w, lat, lon, 0.0, 0.0) == (1.0, 0.0)
    w[1, 1] = np.nan
    assert ls.fog_shares(w, lat, lon, 1.0, 1.0)[0] == 1.0       # the NaN cell is left out
    assert ls.fog_shares(np.full((3, 3), np.nan), lat, lon, 1.0, 1.0) == (None, None)
    assert ls.fog_shares(w, lat, lon, 5.0, 1.0) == (None, None)  # outside the grid


def test_convert_units():
    assert ls.convert("t_2m", 275.15, "K") == (2.0, None)
    assert ls.convert("vmax_10m", 10.0, "m s**-1") == (19, None)   # 19.4 kt
    assert ls.convert("h_snow", 0.052, "m") == (5.2, None)
    assert ls.convert("w_snow", 0.01, "m") == (10.0, None)
    assert ls.convert("w_snow", 10.0, "kg m**-2") == (10.0, None)
    assert ls.convert("tot_prec", 1.234, "kg m**-2") == (1.23, None)
    assert ls.convert("ww", 61.0, "code table") == (61, None)      # ww units are not checked
    assert ls.convert("rain_gsp", 0.0005, "kg m**-2 s**-1") == (1.8, None)   # rate -> mm/h


def test_convert_unknown_units_gives_null_not_a_guess():
    v, issue = ls.convert("t_2m", 20.0, "degC")
    assert v is None and "t_2m" in issue


def test_convert_nan_is_null_without_issue():
    assert ls.convert("vis", float("nan"), "m") == (None, None)


def test_build_json_header():
    s, e = ls.window_utc(date(2026, 12, 2))
    j = ls.build_json({"id": "LBSF"}, dt(2026, 12, 2, 0), s, e, [], {"cape"}, set(), "2026-12-02T06:00:00Z")
    assert j["schema"] == "multiconvect.lbsf_series/1.0" and j["source"] == "MultiConvect"
    assert j["run"] == "2026-12-02T00:00:00Z" and j["generated_at"] == "2026-12-02T06:00:00Z"
    assert j["window"] == {"start": "2026-12-02T10:00:00Z", "end": "2026-12-04T22:00:00Z"}
    assert j["missing_fields"] == ["cape"] and j["units"]["t_c"] == "degC"
    assert set(v[0] for v in ls.SPEC.values()) | {"fog_p", "fog48_p"} == set(j["units"])
    assert j["fog_weights"] == [[1, 2, 1], [2, 4, 2], [1, 2, 1]]


class FakePR:
    """Stands in for tools/points_run: 'cape' has no directory (cape_ml has), snow_gsp has no file for f011."""
    _listings = {}

    def __init__(self, tmp):
        self.tmp = tmp

    def _listing(self, hh, d):
        if d == "cape":
            raise OSError("404")
        return ["x"]

    def _find(self, date_s, hh, d, fxx):
        return "x"

    def _download(self, args):
        _date, _hh, d, fxx, out = args
        if d == "snow_gsp" and fxx == 11:
            return (d, fxx), None
        p = Path(out) / f"{d}_{fxx}.grib"
        p.write_bytes(b"x")
        return (d, fxx), p


def test_extract_with_fake_download():
    import tempfile
    tmp = Path(tempfile.mkdtemp())
    ls._pr = lambda: FakePR(tmp)
    units = {"t_2m": "K", "vmax_10m": "m s**-1", "vis": "m", "tot_prec": "kg m**-2", "h_snow": "m",
             "ww": "code", "cape_ml": "J kg**-1", "rain_con": "kg m**-2 s**-1", "rain_gsp": "kg m**-2 s**-1"}

    def fake_read(path):
        d = path.name.rsplit("_", 1)[0]
        vals, lat, lon = grid()
        base = {"t_2m": 275.15, "vmax_10m": 10.0, "vis": 5000.0, "h_snow": 0.05, "tot_prec": 1.0}.get(d, 1.0)
        return d, np.full_like(vals, base), lat, lon, {"units": units.get(d, "%")}
    ls.pe.read_grid = fake_read
    point = {"id": "LBSF", "lat": 42.6, "lon": 23.4}
    pt, rows, missing, issues = ls.extract(dt(2026, 12, 2, 0), [10, 11], point, tmp / "d")
    assert [r["lead_h"] for r in rows] == [10, 11] and rows[0]["valid"] == "2026-12-02T10:00:00Z"
    assert rows[0]["t_c"] == 2.0 and rows[0]["gust_kt"] == 19 and rows[0]["h_snow_cm"] == 5.0
    assert rows[0]["cape_jkg"] == 1 and "cape" not in missing          # fell back from cape to cape_ml
    assert rows[0]["clcl_pct"] == 1 and not missing
    assert rows[1]["snow_gsp_mm"] is None and "snow_gsp: no file for f011" in issues
    assert not (tmp / "d").exists()                                    # no files left behind
    assert pt["model_elev_m"] == 1.0


if __name__ == "__main__":
    for n, f in list(globals().items()):
        if n.startswith("test_"):
            f()
            print("ok", n)
