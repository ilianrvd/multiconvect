"""Tests for tools/lbsf_table.py. Run: python tests/test_lbsf_table.py (or pytest)."""
import json
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
import lbsf_series as ls  # noqa: E402
import lbsf_table as lt  # noqa: E402

FIXTURE = ROOT / "tests" / "data" / "lbsf_series_20261202.json"
UTC = timezone.utc


def series(issue=date(2026, 12, 2), **over):
    """Dry, cold, calm series for the whole window. over: {key: fn(hour_index, valid_dt) -> value}."""
    start, end = ls.window_utc(issue)
    run = datetime(issue.year, issue.month, issue.day, tzinfo=UTC)
    rows, t = [], start
    while t <= end:
        i = int((t - start).total_seconds() // 3600)
        r = {"valid": lt.fmt(t), "lead_h": int((t - run).total_seconds() // 3600), "t_c": -5.0, "gust_kt": 5,
             "ww": 0, "vis_m": 20000, "cape_jkg": 0, "lpi_con_max_jkg": 0.0, "h_snow_cm": 10.0,
             "tot_prec_mm": 0.0, "snow_con_mm": 0.0, "snow_gsp_mm": 0.0}
        for k, f in over.items():
            r[k] = f(i, t)
        rows.append(r)
        t += timedelta(hours=1)
    return {"run": lt.fmt(run), "window": {"start": lt.fmt(start), "end": lt.fmt(end)}, "point": {"id": "LBSF"},
            "series": rows}


def period(js, label, day="02.12"):
    out = lt.build(js, "2026-12-02T06:00:00Z")
    for d in out["days"]:
        for p in d["periods"]:
            if p["label"] == label and p["date"] == day:
                return p
    raise KeyError((label, day))


def test_periods_winter():
    ps = lt.local_periods(date(2026, 12, 2))
    assert len(ps) == 20 and ps[0][0] == "12-15" and ps[-1][0] == "21-24"
    assert ps[0][2] == datetime(2026, 12, 2, 10, tzinfo=UTC) and ps[0][3] == datetime(2026, 12, 2, 13, tzinfo=UTC)
    assert ps[-1][3] == datetime(2026, 12, 4, 22, tzinfo=UTC)
    assert all(ps[i][3] == ps[i + 1][2] for i in range(19))              # no gaps, no overlaps


def test_periods_clock_changes():
    spring = [(e - s).total_seconds() / 3600 for _l, _d, s, e in lt.local_periods(date(2027, 3, 27))]
    autumn = [(e - s).total_seconds() / 3600 for _l, _d, s, e in lt.local_periods(date(2026, 10, 24))]
    assert sorted(set(spring)) == [2.0, 3.0] and spring.count(2.0) == 1 and sum(spring) == 59
    assert sorted(set(autumn)) == [3.0, 4.0] and autumn.count(4.0) == 1 and sum(autumn) == 61


def test_real_series_20261202():
    out = lt.build(json.loads(FIXTURE.read_text(encoding="utf-8")), "2026-12-02T18:00:00Z")
    ps = [p for d in out["days"] for p in d["periods"]]
    assert [d["date"] for d in out["days"]] == ["02.12", "03.12", "04.12"] and len(ps) == 20
    assert all(not p["missing"] for p in ps)
    assert all(p["cells"]["precipitation"] == lt.DASH for p in ps)          # a dry day
    fog = [(p["date"], p["label"]) for p in ps if "FG" in p["cells"]["hazards"]]
    assert ("03.12", "06-09") in fog and ("03.12", "09-12") in fog          # old series without fog_p: ww of the nearest cell
    assert period(json.loads(FIXTURE.read_text(encoding="utf-8")), "12-15")["cells"]["temperature"] == "-6/-1"


def test_temperature_text():
    assert period(series(t_c=lambda i, t: -0.4 + 0.1 * (i % 4)), "12-15")["cells"]["temperature"] == "0"
    assert period(series(t_c=lambda i, t: 2.6 if i % 2 else 3.4), "12-15")["cells"]["temperature"] == "3"
    p = period(series(t_c=lambda i, t: -6.2 + 1.7 * min(i, 3)), "12-15")
    assert p["cells"]["temperature"] == "-6/-1"


def test_rain_by_ww_and_amount():
    js = series(ww=lambda i, t: 61 if 0 <= i <= 3 else 0, tot_prec_mm=lambda i, t: 0.4 * min(i, 3), t_c=lambda i, t: 4.0)
    p = period(js, "12-15")
    assert p["cells"]["precipitation"] == "дъжд" and p["cells"]["amount"].startswith("1,2 mm")


def test_snow_new_snow_and_cover():
    js = series(ww=lambda i, t: 73 if i <= 3 else 0, tot_prec_mm=lambda i, t: 0.5 * min(i, 3),
                snow_gsp_mm=lambda i, t: 0.5 * min(i, 3), h_snow_cm=lambda i, t: 10.0 + 0.9 * min(i, 3))
    p = period(js, "12-15")
    assert p["cells"]["precipitation"] == "сняг"
    assert p["cells"]["amount"] == "1,5 mm; нов сняг 3 cm"            # the cover (13 cm) is not in the cell
    assert p["snow_cover_cm"] == 12.7 + 0.0 or p["snow_cover_cm"] == 12.7


def test_dry_period_has_no_snow_text():
    p = period(series(), "12-15")
    assert p["cells"]["amount"] == lt.DASH and p["snow_cover_cm"] == 10.0   # a 10 cm cover is not written


def test_snow_without_accumulation_and_small_amounts():
    flat = series(ww=lambda i, t: 73 if i <= 3 else 0, tot_prec_mm=lambda i, t: 0.2 * min(i, 3),
                  snow_gsp_mm=lambda i, t: 0.2 * min(i, 3))             # h_snow stays 10.0
    assert period(flat, "12-15")["cells"]["amount"] == "0,6 mm; без натрупване"
    small = series(ww=lambda i, t: 71 if i <= 3 else 0, tot_prec_mm=lambda i, t: 0.2 * min(i, 3),
                   snow_gsp_mm=lambda i, t: 0.2 * min(i, 3), h_snow_cm=lambda i, t: 10.0 + 0.1 * min(i, 3))
    assert period(small, "12-15")["cells"]["amount"] == "0,6 mm; нов сняг <1 cm"


def test_new_snow_without_h_snow_is_marked():
    js = series(ww=lambda i, t: 73 if i <= 3 else 0, tot_prec_mm=lambda i, t: 0.5 * min(i, 3),
                snow_gsp_mm=lambda i, t: 0.5 * min(i, 3), h_snow_cm=lambda i, t: None)
    p = period(js, "12-15")
    assert "нов сняг н/д" in p["cells"]["amount"] and "h_snow_cm" in p["missing"]


def test_type_from_snow_share_when_ww_shows_nothing():
    def mk(share):
        return series(tot_prec_mm=lambda i, t: 0.4 * min(i, 3), snow_gsp_mm=lambda i, t: 0.4 * share * min(i, 3))
    assert period(mk(0.9), "12-15")["cells"]["precipitation"] == "сняг"
    assert period(mk(0.1), "12-15")["cells"]["precipitation"] == "дъжд"
    assert period(mk(0.5), "12-15")["cells"]["precipitation"] == "суграшица"


def test_mixed_types_heaviest_first():
    js = series(ww=lambda i, t: {0: 61, 1: 73}.get(i, 0))
    assert period(js, "12-15")["cells"]["precipitation"] == "сняг, дъжд"


def test_freezing_precip():
    assert "FZRA" in period(series(ww=lambda i, t: 67 if i == 2 else 0), "12-15")["hazards"]
    assert "FZDZ" in period(series(ww=lambda i, t: 57 if i == 2 else 0), "12-15")["hazards"]


def fogp(p, p48=0.0, hour=1):
    return {"fog_p": lambda i, t: p if i == hour else 0.0, "fog48_p": lambda i, t: p48 if i == hour else 0.0}


def test_fog_probability_thresholds():
    haz = lambda p, p48=0.0: period(series(**fogp(p, p48)), "12-15")["hazards"]    # noqa: E731
    assert haz(0.1875) == []
    assert haz(0.25) == ["малка вероятност за мъгла"]
    assert haz(0.4375) == ["малка вероятност за мъгла"]
    assert haz(0.5) == ["умерена вероятност за мъгла"]
    assert haz(0.75) == ["умерена вероятност за мъгла"]
    assert haz(0.8125) == ["FG"] and haz(1.0) == ["FG"]


def test_fog_rime():
    haz = lambda p, p48: period(series(**fogp(p, p48)), "12-15")["hazards"]        # noqa: E731
    assert haz(0.25, 0.25) == ["малка вероятност за обледеняваща мъгла"]
    assert haz(0.6, 0.25) == ["умерена вероятност за обледеняваща мъгла"]
    assert haz(1.0, 0.5) == ["FG (обледеняваща мъгла)"]
    assert haz(1.0, 0.1875) == ["FG"]                       # too few rime cells: plain fog
    assert haz(0.1, 0.1) == []


def test_fog_is_the_maximum_over_the_period_hours():
    js = series(fog_p=lambda i, t: {0: 0.1, 1: 0.6, 2: 0.3, 3: 0.0}.get(i, 0.0), fog48_p=lambda i, t: 0.0)
    p = period(js, "12-15")
    assert p["hazards"] == ["умерена вероятност за мъгла"] and p["fog_p_max"] == 0.6


def test_fog_falls_back_to_nearest_cell_without_fog_p():
    assert period(series(ww=lambda i, t: 45 if i == 1 else 0), "12-15")["hazards"] == ["FG"]
    assert period(series(ww=lambda i, t: 48 if i == 1 else 0), "12-15")["hazards"] == ["FG (обледеняваща мъгла)"]
    assert period(series(), "12-15")["hazards"] == []


def test_tsra():
    assert "TSRA" in period(series(ww=lambda i, t: 96 if i == 2 else 0), "12-15")["hazards"]
    model = dict(cape_jkg=lambda i, t: 800, lpi_con_max_jkg=lambda i, t: 2.0, tot_prec_mm=lambda i, t: 0.4 * min(i, 3))
    assert "TSRA" in period(series(**model), "12-15")["hazards"]
    weak = dict(model, tot_prec_mm=lambda i, t: 0.05 * min(i, 3))
    assert "TSRA" not in period(series(**weak), "12-15")["hazards"]
    nolpi = dict(model, lpi_con_max_jkg=lambda i, t: None)
    assert "TSRA" not in period(series(**nolpi), "12-15")["hazards"]


def test_gusts_over_30():
    assert period(series(gust_kt=lambda i, t: 35 if i == 2 else 5), "12-15")["hazards"] == ["GUST 35 kt"]
    assert period(series(gust_kt=lambda i, t: 30), "12-15")["hazards"] == []
    assert period(series(gust_kt=lambda i, t: 35 if i == 0 else 5), "12-15")["hazards"] == []   # start hour: gust belongs to the previous period


def test_blsn_needs_all_conditions():
    base = dict(h_snow_cm=lambda i, t: 6.0, gust_kt=lambda i, t: 22, snow_gsp_mm=lambda i, t: 1.0 if i > 0 else 0.0,
                tot_prec_mm=lambda i, t: 1.0 if i > 0 else 0.0, t_c=lambda i, t: -5.0)
    p = period(series(**base), "15-18")
    assert "BLSN (възможен)" in p["hazards"]
    assert "BLSN (възможен)" not in period(series(**dict(base, t_c=lambda i, t: 0.5)), "15-18")["hazards"]
    assert "BLSN (възможен)" not in period(series(**dict(base, gust_kt=lambda i, t: 10)), "15-18")["hazards"]
    assert "BLSN (възможен)" not in period(series(**dict(base, h_snow_cm=lambda i, t: 1.0)), "15-18")["hazards"]
    assert "BLSN (възможен)" not in period(series(**dict(base, snow_gsp_mm=lambda i, t: 0.0)), "15-18")["hazards"]


def test_missing_hour_raises():
    js = series()
    del js["series"][5]
    try:
        lt.build(js, "x")
    except ValueError as e:
        assert "no row" in str(e)
        return
    raise AssertionError("expected ValueError")


def test_missing_value_is_marked_not_guessed():
    js = series(tot_prec_mm=lambda i, t: None)
    p = period(js, "12-15")
    assert p["missing"] == ["tot_prec_mm"] and p["cells"]["amount"].startswith("н/д")


def test_header_and_days():
    out = lt.build(series(), "2026-12-02T06:00:00Z")
    assert out["schema"] == "multiconvect.lbsf_table/1.0" and out["issue_date"] == "2026-12-02"
    assert out["tz"] == "Europe/Sofia" and out["point"] == "LBSF" and out["cadence_min"] == 1440
    assert [len(d["periods"]) for d in out["days"]] == [4, 8, 8]
    assert all(p["cells"]["other"] == "" for d in out["days"] for p in d["periods"])


if __name__ == "__main__":
    for n, f in list(globals().items()):
        if n.startswith("test_"):
            f()
            print("ok", n)
