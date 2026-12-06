"""Stage 2 of the LBSF table (docs/lbsf_table.md): hourly ICON-EU series at LBSF for the table window.

Downloads the needed ICON-EU single-level fields of one run lead by lead (only one lead on disk at a
time), takes the value at the airport point and writes lbsf_series.json (docs/lbsf_series.md).
No GFS or IFS. Accumulated precipitation stays cumulative since the run start; the period
differences are made in stage 3.

Usage: python tools/lbsf_series.py [--issue-date YYYY-MM-DD] [--run-date YYYY-MM-DD --run-hour HH]
                                   [--point LBSF] [--out lbsf_series.json]
"""
import argparse
import json
import logging
import math
import shutil
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))
import point_extract as pe  # noqa: E402

logger = logging.getLogger("lbsf_series")
TZ = ZoneInfo("Europe/Sofia")
SCHEMA = "multiconvect.lbsf_series/1.0"
ID = lambda x: x  # noqa: E731

# DWD field -> (output key, {accepted units: conversion}, decimals, interpolation)
# Units are the cfgrib `units` attribute, normalised by norm_units(). None = not checked (code table).
# A unit that is not listed gives null and an entry in `issues`; a value is never converted by guess.
_MM = {"kgm-2": ID, "mm": ID}
SPEC = {
    "t_2m": ("t_c", {"k": lambda x: x - pe.KELVIN}, 1, "bilinear"),
    "vmax_10m": ("gust_kt", {"ms-1": lambda x: x * pe.MS_TO_KT}, 0, "bilinear"),
    "ww": ("ww", None, 0, "nearest"),
    "vis": ("vis_m", {"m": ID}, 0, "bilinear"),
    "clcl": ("clcl_pct", {"%": ID}, 0, "bilinear"),
    "clcm": ("clcm_pct", {"%": ID}, 0, "bilinear"),
    "clch": ("clch_pct", {"%": ID}, 0, "bilinear"),
    "clct": ("clct_pct", {"%": ID}, 0, "bilinear"),
    "cape": ("cape_jkg", {"jkg-1": ID}, 0, "bilinear"),
    "lpi_con_max": ("lpi_con_max_jkg", {"jkg-1": ID}, 1, "bilinear"),
    "h_snow": ("h_snow_cm", {"m": lambda x: x * 100.0}, 1, "bilinear"),
    "w_snow": ("w_snow_mm", {"m": lambda x: x * 1000.0, "kgm-2": ID}, 1, "bilinear"),
    "rho_snow": ("rho_snow_kgm3", {"kgm-3": ID}, 0, "bilinear"),
    "snowlmt": ("snowlmt_m", {"m": ID}, 0, "bilinear"),
    "tot_prec": ("tot_prec_mm", _MM, 2, "bilinear"),
    # rain_con / rain_gsp are rates in GRIB (kg m-2 s-1), not accumulations: value at the valid hour, mm/h
    "rain_con": ("rain_con_mmh", {"kgm-2s-1": lambda x: x * 3600.0}, 2, "bilinear"),
    "rain_gsp": ("rain_gsp_mmh", {"kgm-2s-1": lambda x: x * 3600.0}, 2, "bilinear"),
    "snow_con": ("snow_con_mm", _MM, 2, "bilinear"),
    "snow_gsp": ("snow_gsp_mm", _MM, 2, "bilinear"),
}
# DWD directory names to try, in order. The first that lists files wins (cape: name not verified).
DIRS = {"cape": ["cape", "cape_ml"]}
# the table cannot be made without these; the others give null and an entry in `missing_fields`
# vis is not required: DWD stopped ICON-EU VIS after 30.11.2026; fog comes from ww of the point and its surroundings (fog_shares)
REQUIRED = ["t_2m", "vmax_10m", "ww", "tot_prec", "rain_con", "rain_gsp", "snow_con", "snow_gsp", "h_snow"]
MAX_HOURLY_LEAD = 78          # ICON-EU is hourly to f078, then 3-hourly
RUN_HOURS = (0, 6, 12, 18)


def norm_units(u):
    """'m s**-1' -> 'ms-1', 'J kg**-1' -> 'jkg-1', 'K' -> 'k'."""
    return str(u or "").lower().replace("**", "").replace("^", "").replace(" ", "")


def window_utc(issue_date):
    """UTC span of the table: 12:00 local on the issue date to 00:00 local three days later (60 h of local clock)."""
    start = datetime(issue_date.year, issue_date.month, issue_date.day, 12, tzinfo=TZ)
    d3 = issue_date + timedelta(days=3)
    end = datetime(d3.year, d3.month, d3.day, 0, tzinfo=TZ)
    return start.astimezone(timezone.utc), end.astimezone(timezone.utc)


def leads_for(run_dt, start, end):
    """Hourly leads whose valid time is in [start, end]. Raises if the window starts before the run."""
    first = int((start - run_dt).total_seconds() // 3600)
    last = int((end - run_dt).total_seconds() // 3600)
    if first < 0:
        raise ValueError(f"run {run_dt:%Y-%m-%d %Hz} is later than the table start {start:%Y-%m-%d %H}Z")
    return list(range(first, last + 1))


def candidate_runs(issue_date):
    """00z of the issue date first, then the earlier runs (the 00z run is the operational one)."""
    d0 = datetime(issue_date.year, issue_date.month, issue_date.day, tzinfo=timezone.utc)
    prev = d0 - timedelta(days=1)
    return [d0] + [prev.replace(hour=h) for h in reversed(RUN_HOURS)]


def pick_run(issue_date, is_complete):
    """First candidate run for which is_complete(run_dt, last_lead) is true and whose last lead is hourly."""
    start, end = window_utc(issue_date)
    for run_dt in candidate_runs(issue_date):
        try:
            leads = leads_for(run_dt, start, end)
        except ValueError:
            continue
        if leads[-1] > MAX_HOURLY_LEAD:
            logger.info(f"run {run_dt:%Y-%m-%d %Hz}: f{leads[-1]:03d} is past the hourly range")
            continue
        if is_complete(run_dt, leads[-1]):
            return run_dt
        logger.info(f"run {run_dt:%Y-%m-%d %Hz} not complete")
    raise RuntimeError(f"No usable ICON-EU run for issue date {issue_date}")


def nearest(vals, lat, lon, plat, plon):
    """Value of the nearest grid cell (for code fields such as ww, which must not be interpolated)."""
    if not (lat[0] <= plat <= lat[-1] and lon[0] <= plon <= lon[-1]):
        return float("nan")
    i = int(abs(lat - plat).argmin())
    j = int(abs(lon - plon).argmin())
    return float(vals[i, j])


FOG_WW = (45, 48)          # fog; fog depositing rime (freezing fog)
FOG_RIME_WW = (48,)
# weights of the 3x3 cells around the nearest one: centre 4, edges 2, corners 1 (of 16)
FOG_W = ((1, 2, 1), (2, 4, 2), (1, 2, 1))


def fog_shares(vals, lat, lon, plat, plon):
    """(p_fog, p_rime): weighted share of the 3x3 cells around the nearest cell with ww 45/48 and with ww 48.
    Cells outside the grid or NaN are left out and the weights renormalised. (None, None) if no cell is usable."""
    if not (lat[0] <= plat <= lat[-1] and lon[0] <= plon <= lon[-1]):
        return None, None
    i0 = int(abs(lat - plat).argmin())
    j0 = int(abs(lon - plon).argmin())
    tot = fog = rime = 0.0
    for di in (-1, 0, 1):
        for dj in (-1, 0, 1):
            i, j = i0 + di, j0 + dj
            if not (0 <= i < len(lat) and 0 <= j < len(lon)):
                continue
            v = float(vals[i, j])
            if math.isnan(v):
                continue
            w = FOG_W[di + 1][dj + 1]
            tot += w
            if round(v) in FOG_WW:
                fog += w
            if round(v) in FOG_RIME_WW:
                rime += w
    if tot == 0:
        return None, None
    return round(fog / tot, 4), round(rime / tot, 4)


def convert(field, raw, units):
    """(value, issue). NaN raw -> (None, None). Unknown units -> (None, message)."""
    key, conv, nd, _how = SPEC[field]
    if raw is None or (isinstance(raw, float) and math.isnan(raw)):
        return None, None
    if conv is None:
        v = raw
    else:
        f = conv.get(norm_units(units))
        if f is None:
            return None, f"{field}: unexpected units {units!r}"
        v = f(raw)
    return (int(round(v)) if nd == 0 else round(v, nd)), None


def build_json(point, run_dt, start, end, rows, missing, issues, generated_at):
    iso = lambda t: t.strftime("%Y-%m-%dT%H:%M:%SZ")  # noqa: E731
    return {"schema": SCHEMA, "generated_at": generated_at, "source": "MultiConvect", "run": iso(run_dt),
            "cadence_min": 1440, "model": "icon_eu", "point": point,
            "window": {"start": iso(start), "end": iso(end)},
            "units": {**{v[0]: UNIT_LABEL[k] for k, v in SPEC.items()},
                      "fog_p": "share 0-1 of the 3x3 cells around the point with ww 45/48",
                      "fog48_p": "share 0-1 of the 3x3 cells with ww 48"},
            "fog_weights": [list(r) for r in FOG_W],
            "missing_fields": sorted(missing), "issues": sorted(issues), "series": rows}


UNIT_LABEL = {"t_2m": "degC", "vmax_10m": "kt", "ww": "code", "vis": "m", "clcl": "%", "clcm": "%", "clch": "%",
              "clct": "%", "cape": "J/kg", "lpi_con_max": "J/kg", "h_snow": "cm", "w_snow": "mm",
              "rho_snow": "kg/m3", "snowlmt": "m", "tot_prec": "mm cumulative since run start",
              "rain_con": "mm/h rate at the valid time", "rain_gsp": "mm/h rate at the valid time",
              "snow_con": "mm cumulative since run start", "snow_gsp": "mm cumulative since run start"}


# ---- network part (not covered by the unit tests; DWD is reachable from the Actions runner only) ----

def _pr():
    import points_run as pr  # lazy: pulls in the other tools
    return pr


def resolve_dirs(run_hour):
    """canonical field -> DWD directory that lists files; fields without any are missing."""
    pr = _pr()
    out = {}
    for f in SPEC:
        for d in DIRS.get(f, [f]):
            try:
                if pr._listing(run_hour, d):
                    out[f] = d
                    break
            except Exception as e:  # requests.RequestException, 404 for a name that does not exist
                logger.info(f"{f}: directory {d} not usable ({e})")
    return out


def run_complete(run_dt, last_lead):
    """Every required field has its last-lead file, and hsurf exists."""
    pr = _pr()
    pr._listings.clear()
    date_s, hh = run_dt.strftime("%Y-%m-%d"), run_dt.hour
    try:
        dirs = resolve_dirs(hh)
        if any(f not in dirs for f in REQUIRED):
            return False
        return all(pr._find(date_s, hh, dirs[f], last_lead) for f in REQUIRED)
    except Exception as e:
        logger.warning(f"completeness check failed: {e}")
        return False


def extract(run_dt, leads, point, data_dir):
    pr = _pr()
    date_s, hh = run_dt.strftime("%Y-%m-%d"), run_dt.hour
    pr._listings.clear()
    dirs = resolve_dirs(hh)
    missing = {f for f in SPEC if f not in dirs}
    issues, rows = set(), []
    plat, plon = point["lat"], point["lon"]
    data_dir.mkdir(parents=True, exist_ok=True)

    def at(path, how):
        # .npz from points_run._download (DWD native-grid feed, since 2026-12-03), else a regular GRIB
        read = pr.read_npz if str(path).endswith(".npz") else pe.read_grid
        _n, vals, lat, lon, attrs = read(path)
        fn = nearest if how == "nearest" else pe.bilinear
        return fn(vals, lat, lon, plat, plon), attrs.get("units") or attrs.get("GRIB_units")

    hs = pr._download((date_s, hh, "hsurf", 0, data_dir))[1]
    point = dict(point, model_elev_m=None)
    if hs is not None:
        v, _u = at(hs, "bilinear")
        point["model_elev_m"] = None if math.isnan(v) else round(v, 1)
        Path(hs).unlink()
    for lead in leads:
        jobs = [(date_s, hh, dirs[f], lead, data_dir) for f in SPEC if f in dirs]
        with ThreadPoolExecutor(max_workers=6) as ex:
            got = dict(ex.map(pr._download, jobs))
        row = {"valid": (run_dt + timedelta(hours=lead)).strftime("%Y-%m-%dT%H:%M:%SZ"), "lead_h": lead,
               "fog_p": None, "fog48_p": None}
        for f, (key, _c, _nd, how) in SPEC.items():
            path = got.get((dirs.get(f), lead)) if f in dirs else None
            if path is None:
                row[key] = None
                if f in dirs:
                    issues.add(f"{f}: no file for f{lead:03d}")
                continue
            if f == "ww":
                read = pr.read_npz if str(path).endswith(".npz") else pe.read_grid
                _n, wv, wlat, wlon, _a = read(path)
                row["fog_p"], row["fog48_p"] = fog_shares(wv, wlat, wlon, plat, plon)
            raw, units = at(path, how)
            row[key], issue = convert(f, raw, units)
            if issue:
                issues.add(issue)
            Path(path).unlink()
        rows.append(row)
        logger.info(f"f{lead:03d} done")
    shutil.rmtree(data_dir, ignore_errors=True)
    return point, rows, missing, issues


def required_ok(missing, issues):
    """False if a required field is missing or has a problem (the table cannot be made)."""
    return not (set(missing) & set(REQUIRED) or any(i.split(":")[0] in REQUIRED for i in issues))


def make_series(issue, run_dt, point_id, data_dir):
    """Download the run and return (document, missing, issues). Raises if the point is unknown."""
    start, end = window_utc(issue)
    leads = leads_for(run_dt, start, end)
    logger.info(f"issue {issue}, run {run_dt:%Y-%m-%d %Hz}, window {start:%Y-%m-%d %H}Z to {end:%Y-%m-%d %H}Z, "
                f"f{leads[0]:03d}-f{leads[-1]:03d}")
    pts = pe.fetch_json(_pr().RAW + "points.json")["points"]
    p = next((x for x in pts if x["id"] == point_id), None)
    if p is None:
        raise ValueError(f"point {point_id} not in points.json")
    point = {"id": p["id"], "lat": p["lat"], "lon": p["lon"]}
    point, rows, missing, issues = extract(run_dt, leads, point, Path(data_dir))
    gen = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    doc = build_json(point, run_dt, start, end, rows, missing, issues, gen)
    return doc, missing, issues


def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    ap = argparse.ArgumentParser()
    ap.add_argument("--issue-date", help="local date of issue, YYYY-MM-DD (default: today in Europe/Sofia)")
    ap.add_argument("--run-date"); ap.add_argument("--run-hour", type=int)
    ap.add_argument("--point", default="LBSF")
    ap.add_argument("--out", default="lbsf_series.json")
    ap.add_argument("--data", default="data/lbsf_icon")
    a = ap.parse_args()
    issue = date.fromisoformat(a.issue_date) if a.issue_date else datetime.now(TZ).date()
    if a.run_date and a.run_hour is not None:
        run_dt = datetime.strptime(f"{a.run_date} {a.run_hour:02d}", "%Y-%m-%d %H").replace(tzinfo=timezone.utc)
    else:
        run_dt = pick_run(issue, run_complete)
    try:
        doc, missing, issues = make_series(issue, run_dt, a.point, a.data)
    except ValueError as e:
        raise SystemExit(str(e))
    Path(a.out).write_text(json.dumps(doc, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    rows = doc["series"]
    logger.info(f"{a.out}: {len(rows)} leads, missing fields {sorted(missing)}, issues {len(issues)}")
    for r in (rows[0], rows[len(rows) // 2], rows[-1]):   # the artifact is not readable from outside Actions
        logger.info("sample " + json.dumps(r, separators=(",", ":")))
    for i in sorted(issues):
        logger.warning(i)
    if not required_ok(missing, issues):
        raise SystemExit("required fields incomplete")


if __name__ == "__main__":
    main()
