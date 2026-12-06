"""Stage 3 of the LBSF table (docs/lbsf_table.md): periods, cell texts and hazards from lbsf_series.json.

Reads the hourly series of stage 2 and writes lbsf_table.json (docs/lbsf_table_json.md): one entry per
local 3-hour period with the numbers and the Bulgarian texts of the cells. No .docx here (stage 4).
Usage: python tools/lbsf_table.py [--series lbsf_series.json] [--out lbsf_table.json]
"""
import argparse
import json
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

TZ = ZoneInfo("Europe/Sofia")
SCHEMA = "multiconvect.lbsf_table/1.0"
DASH = "—"
# thresholds (docs/lbsf_table.md)
MIN_PRECIP_MM = 0.1
FOG_LOW, FOG_MODERATE, FOG_HIGH = 0.2, 0.5, 0.8     # share of the cells around the point with fog (ww 45/48)
GUST_KT = 30
TSRA_CAPE, TSRA_LPI, TSRA_MM = 500.0, 0.0, 0.5
BLSN_SNOW_CM, BLSN_T_C, BLSN_GUST_KT = 2.0, -2.0, 20
SNOW_SHARE, RAIN_SHARE = 0.7, 0.3        # share of snow in the precipitation: above = snow, below = rain

# ww -> precipitation class (the codes ICON-EU uses plus the neighbouring standard ones)
WW_CLASS = {}
for c in range(50, 56): WW_CLASS[c] = "drizzle"            # noqa: E701
for c in (56, 57): WW_CLASS[c] = "fz_drizzle"              # noqa: E701
for c in (58, 59): WW_CLASS[c] = "drizzle"                 # noqa: E701
for c in range(60, 66): WW_CLASS[c] = "rain"               # noqa: E701
for c in (66, 67): WW_CLASS[c] = "fz_rain"                 # noqa: E701
for c in (68, 69): WW_CLASS[c] = "sleet"                   # noqa: E701
for c in range(70, 76): WW_CLASS[c] = "snow"               # noqa: E701
WW_CLASS[77] = "snow"
for c in (80, 81, 82): WW_CLASS[c] = "rain_showers"        # noqa: E701
for c in (83, 84): WW_CLASS[c] = "sleet_showers"           # noqa: E701
for c in (85, 86): WW_CLASS[c] = "snow_showers"            # noqa: E701
# priority: the heaviest first; this is also the order in the cell
ORDER = ["fz_rain", "fz_drizzle", "snow", "snow_showers", "sleet", "sleet_showers", "rain", "rain_showers", "drizzle"]
LABEL = {"fz_rain": "замръзващ дъжд", "fz_drizzle": "замръзващ ръмеж", "snow": "сняг",
         "snow_showers": "превалявания от сняг", "sleet": "суграшица",
         "sleet_showers": "превалявания от суграшица", "rain": "дъжд",
         "rain_showers": "превалявания от дъжд", "drizzle": "ръмеж"}


def num(x, nd=0):
    """Number with a decimal comma, no trailing zero for whole values."""
    s = f"{x:.{nd}f}".replace(".", ",")
    return s.replace("-0", "-") if s in ("-0", "-0,0") else s


def local_periods(issue):
    """[(label, local_date, start_utc, end_utc)]: 12-15 .. 21-24 of the issue date, then 00-03 .. 21-24 for two days.
    Boundaries are local clock times, so on a clock-change day a period can be 2 or 4 hours long."""
    out = []
    for k in range(3):
        d = issue + timedelta(days=k)
        for h in range(12 if k == 0 else 0, 24, 3):
            def at(hh):
                dd = d + timedelta(days=1) if hh == 24 else d
                return datetime(dd.year, dd.month, dd.day, hh % 24, tzinfo=TZ).astimezone(timezone.utc)
            out.append((f"{h:02d}-{h + 3:02d}", d, at(h), at(h + 3)))
    return out


def parse(t):
    return datetime.strptime(t, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)


def fmt(t):
    return t.strftime("%Y-%m-%dT%H:%M:%SZ")


def vals(rows, key):
    return [r[key] for r in rows if r.get(key) is not None]


def classify(rows_incl, amount, snow_mm):
    """Precipitation classes of the period, heaviest first. ww gives them; where ww shows none (or only
    thunderstorm codes) and the period has measurable precipitation, the share of snow decides."""
    cls = {WW_CLASS[r["ww"]] for r in rows_incl if r.get("ww") in WW_CLASS}
    if not cls and amount is not None and amount >= MIN_PRECIP_MM:
        share = (snow_mm or 0.0) / amount
        cls = {"snow" if share > SNOW_SHARE else "rain" if share < RAIN_SHARE else "sleet"}
    return [c for c in ORDER if c in cls]


def fog_shares(rows):
    """(max share of fog cells, max share of rime-fog cells) over the hours of the period. A series without
    fog_p (made before 06.12.2026) falls back to the nearest cell: ww 45/48 = 1, otherwise 0."""
    fog, rime = [], []
    for r in rows:
        if r.get("fog_p") is not None:
            fog.append(r["fog_p"])
            rime.append(r.get("fog48_p") or 0.0)
        elif r.get("ww") is not None:
            fog.append(1.0 if r["ww"] in (45, 48) else 0.0)
            rime.append(1.0 if r["ww"] == 48 else 0.0)
    return (max(fog), max(rime)) if fog else (0.0, 0.0)


def build_period(label, d, s, e, by, series_start, snow24):
    """by: {valid datetime: row}. Returns the period entry; missing inputs give None and an `issues` entry."""
    hours = [s + timedelta(hours=i) for i in range(int((e - s).total_seconds() // 3600) + 1)]
    miss = [h for h in hours if h not in by]
    if miss:
        raise ValueError(f"series has no row for {fmt(miss[0])} (period {label} of {d})")
    incl = [by[h] for h in hours]                        # start .. end (temperature, ww, vis, cape)
    after = incl[1:]                                     # after start .. end (gusts, hourly maxima)
    issues = []
    r0, r1 = by[s], by[e]

    t = vals(incl, "t_c")
    t_min, t_max = (min(t), max(t)) if t else (None, None)
    if t_min is None:
        issues.append("t_c")
        cell_t = "н/д"
    else:
        lo, hi = int(round(t_min)), int(round(t_max))
        cell_t = str(lo) if lo == hi else f"{lo}/{hi}"

    def delta(key):
        a, b = r0.get(key), r1.get(key)
        return None if a is None or b is None else max(b - a, 0.0)

    amount = delta("tot_prec_mm")
    snow_a, snow_b = delta("snow_gsp_mm"), delta("snow_con_mm")
    snow_mm = None if snow_a is None and snow_b is None else (snow_a or 0.0) + (snow_b or 0.0)
    if amount is None:
        issues.append("tot_prec_mm")
    cls = classify(incl, amount, snow_mm)
    snow_cm = r1.get("h_snow_cm")          # total cover: kept in the JSON and used for BLSN, not written in the cell
    snowing = snow_mm is not None and snow_mm >= MIN_PRECIP_MM
    new_cm = delta("h_snow_cm") if snowing else None    # the model's own change of the cover (its fresh-snow density)

    cell_p = ", ".join(LABEL[c] for c in cls) if cls else DASH
    parts = []
    if amount is None:
        parts.append("н/д")
    elif amount >= MIN_PRECIP_MM:
        parts.append(f"{num(amount, 1)} mm")
    if snowing:
        if new_cm is None:
            issues.append("h_snow_cm")
            parts.append("нов сняг н/д")
        elif new_cm >= 1:
            parts.append(f"нов сняг {num(new_cm, 0)} cm")
        elif new_cm > 0:
            parts.append("нов сняг <1 cm")
        else:
            parts.append("без натрупване")             # snow falls but the cover does not grow (melting, settling)
    cell_q = "; ".join(parts) if parts else DASH

    # hazards
    hz = []
    ww = {r.get("ww") for r in incl}
    if ww & {66, 67}:
        hz.append("FZRA")
    if ww & {56, 57}:
        hz.append("FZDZ")
    fog_p, rime_p = fog_shares(incl)
    if fog_p >= FOG_LOW:
        rime = rime_p >= FOG_LOW                       # enough of the fog cells show rime
        kind = "обледеняваща мъгла" if rime else "мъгла"
        if fog_p >= FOG_HIGH:
            hz.append("FG (обледеняваща мъгла)" if rime else "FG")
        else:
            hz.append(f"{'умерена' if fog_p >= FOG_MODERATE else 'малка'} вероятност за {kind}")
    cape = vals(incl, "cape_jkg")
    lpi = [by[h]["lpi_con_max_jkg"] for h in [s + timedelta(hours=i) for i in range(1, int((e - s).total_seconds() // 3600) + 2)]
           if h in by and by[h].get("lpi_con_max_jkg") is not None]
    tsra_ww = bool(ww & set(range(95, 100)))
    tsra_model = bool(cape and max(cape) >= TSRA_CAPE and lpi and max(lpi) > TSRA_LPI
                      and amount is not None and amount >= TSRA_MM)
    if tsra_ww or tsra_model:
        hz.append("TSRA")
    g = vals(after, "gust_kt")
    gust = max(g) if g else None
    if gust is not None and gust > GUST_KT:
        hz.append(f"GUST {gust} kt")
    blsn = bool(snow_cm is not None and snow_cm >= BLSN_SNOW_CM and t_max is not None and t_max <= BLSN_T_C
                and gust is not None and gust >= BLSN_GUST_KT and snow24 is not None and snow24 >= MIN_PRECIP_MM)
    if blsn:
        hz.append("BLSN (възможен)")
    return {"label": label, "date": d.strftime("%d.%m"), "start": fmt(s), "end": fmt(e),
            "t_min": None if t_min is None else round(t_min, 1), "t_max": None if t_max is None else round(t_max, 1),
            "precip_mm": None if amount is None else round(amount, 2), "precip_classes": cls,
            "snow_cover_cm": snow_cm, "new_snow_cm": None if not new_cm else round(new_cm, 1),
            "gust_max_kt": gust, "fog_p_max": fog_p, "fog48_p_max": rime_p,
            "hazards": hz, "missing": issues,
            "cells": {"temperature": cell_t, "precipitation": cell_p, "amount": cell_q,
                      "hazards": ", ".join(hz) if hz else DASH, "other": ""}}


def snow_last24(by, s, e, run):
    """Snow (mm water equivalent) accumulated in the 24 h before the period end, within the run.
    Before the first series hour the baseline is the run start (accumulations start at 0 there)."""
    def acc(h):
        r = by.get(h)
        if r is None or r.get("snow_gsp_mm") is None and r.get("snow_con_mm") is None:
            return None
        return (r.get("snow_gsp_mm") or 0.0) + (r.get("snow_con_mm") or 0.0)
    end = acc(e)
    if end is None:
        return None
    base_t = e - timedelta(hours=24)
    base = 0.0 if base_t < min(by) else acc(base_t)
    return None if base is None else max(end - base, 0.0)


def build(series, generated_at):
    by = {parse(r["valid"]): r for r in series["series"]}
    run = parse(series["run"])
    w0 = parse(series["window"]["start"])
    issue = w0.astimezone(TZ).date()
    periods = []
    for label, d, s, e in local_periods(issue):
        periods.append(build_period(label, d, s, e, by, w0, snow_last24(by, s, e, run)))
    days = []
    for p in periods:
        if not days or days[-1]["date"] != p["date"]:
            days.append({"date": p["date"], "periods": []})
        days[-1]["periods"].append(p)
    return {"schema": SCHEMA, "generated_at": generated_at, "source": "MultiConvect", "run": series["run"],
            "cadence_min": 1440, "model": "icon_eu", "point": series["point"]["id"],
            "issue_date": issue.isoformat(), "tz": "Europe/Sofia", "days": days}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--series", default="lbsf_series.json")
    ap.add_argument("--out", default="lbsf_table.json")
    a = ap.parse_args()
    series = json.loads(Path(a.series).read_text(encoding="utf-8"))
    gen = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    out = build(series, gen)
    Path(a.out).write_text(json.dumps(out, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    n = sum(len(d["periods"]) for d in out["days"])
    bad = [(p["date"], p["label"], p["missing"]) for d in out["days"] for p in d["periods"] if p["missing"]]
    print(f"{a.out}: {n} periods, issue {out['issue_date']}, run {out['run']}, periods with missing data: {len(bad)}")
    if bad:
        print(bad, file=sys.stderr)
        raise SystemExit(1)


if __name__ == "__main__":
    main()
