"""Stage 2b: download ICON-EU fields for one run and extract per-point rows (docs/archive_points.md in fogNowcast).

Since 2026-12-03 the fields come from DWD's native-grid feed (/weather/nwp/v1/m/icon-eu/), remapped to the
old regular 0.0625 deg grid over the domain (downloaders/icon_native.py); each field is a small .npz with
vals, lat, lon and units. Same grids, same point rows and fog fields as before.

Independent of run.py / forecast.yml: ICON-EU only, no GFS/IFS. Writes one CSV with the archive columns.
Usage: python tools/points_run.py [--date YYYY-MM-DD --run HH] [--fmax 30] [--out points_rows.csv]
"""
import argparse
import csv
import logging
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path

import numpy as np
import requests

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import point_extract as pe  # noqa: E402
import fog_fields as ff  # noqa: E402
from downloaders import icon_native as icn  # noqa: E402
from downloaders import icon_downloader as idl  # noqa: E402

logger = logging.getLogger("points_run")
RAW = "https://raw.githubusercontent.com/ilianrvd/fogNowcast/main/static/"
BASE = icn.BASE
HOURLY = ["t_2m", "td_2m", "u_10m", "v_10m", "clcl"]
COLUMNS = ["run", "valid", "lead_h", "point", "model", "t", "td", "wind_kt", "wind_dir",
           "cloud_low_pct", "model_elev_m"]
_listings = {}
_lock = threading.Lock()


def _listing(run_hour, field):
    """Runs of the field on the server (non-empty when the field exists). run_hour is kept for the callers."""
    key = (run_hour, field)
    if key not in _listings:
        _listings[key] = sorted(icn.list_runs(field))
    return _listings[key]


def _find(run_date, run_hour, field, fxx):
    """URL of the field's file for the lead, or None if it is not on the server yet."""
    run = idl.run_dt(run_date, run_hour)
    key = (run_date, run_hour, field)
    if key not in _listings:
        try:
            _listings[key] = icn.list_steps(field, run)
        except requests.HTTPError:          # no such run (or field) yet
            _listings[key] = set()
    return icn.url(field, run, 0 if field == "hsurf" else fxx) if (0 if field == "hsurf" else fxx) in _listings[key] else None


def run_complete(run_date, run_hour, fmax):
    """True when every hourly field of the last lead and hsurf are on the server."""
    try:
        return all(_find(run_date, run_hour, f, fmax) for f in HOURLY) and bool(_find(run_date, run_hour, "hsurf", 0))
    except requests.RequestException as e:
        logger.warning(f"listing failed: {e}")
        return False


def find_latest_run(fmax, now=None, max_back_h=36, wait_min=0, poll_min=5, min_age_h=4, sleep=time.sleep, clock=None):
    """Newest complete run. A newest nominal run that is at least min_age_h old should already be on the server
    (DWD normally has f030 about 3-4 h after the nominal time); when it is not, wait for it up to wait_min minutes
    (poll every poll_min) before falling back to the previous run. Without this a late DWD feed meant the run was
    skipped for good: the next job already sees a newer run (2026-12-03: 06z and 12z missing from archive-points)."""
    clock = clock or (lambda: datetime.now(timezone.utc))
    now = now or clock()
    t = now.replace(minute=0, second=0, microsecond=0)
    t -= timedelta(hours=t.hour % 6)
    deadline = now + timedelta(minutes=wait_min)
    waited = False
    for i in range(max_back_h // 6 + 1):
        while True:
            _listings.clear()
            d = t.strftime("%Y-%m-%d")
            if run_complete(d, t.hour, fmax):
                if waited:
                    logger.info(f"run {d} {t.hour:02d}z became complete after waiting")
                return d, t.hour
            logger.info(f"run {d} {t.hour:02d}z not complete yet")
            late = (now - t) >= timedelta(hours=min_age_h)
            if i == 0 and late and clock() + timedelta(minutes=poll_min) <= deadline:
                waited = True
                sleep(poll_min * 60)
                continue
            break
        t -= timedelta(hours=6)
    raise RuntimeError("No complete ICON-EU run found")


def _units(raw):
    import eccodes
    gid = eccodes.codes_new_from_message(raw)
    try:
        return eccodes.codes_get(gid, "units")
    except Exception:
        return ""
    finally:
        eccodes.codes_release(gid)


def _download(args):
    """Download one field and remap it to the regular grid over the domain -> .npz (vals, lat, lon, units)."""
    run_date, run_hour, field, fxx, out = args
    url = _find(run_date, run_hour, field, fxx)
    if not url:
        return (field, fxx), None
    path = out / f"{field}_{run_date.replace('-', '')}{run_hour:02d}_{fxx:03d}.npz"
    if not path.exists():
        try:
            raw = idl._get(url)
            vals, uuid = icn.decode(raw)
            remap = idl.remap_for(ff.load_domain(), out.parent / "icon_weights")
            with _lock:
                icn.ensure_weights(remap, idl.run_dt(run_date, run_hour), uuid, idl._get)
            grid = remap.apply(vals, field)
            tmp = path.with_suffix(".tmp")
            with open(tmp, "wb") as f:
                np.savez_compressed(f, vals=grid, lat=remap.lat, lon=remap.lon, units=_units(raw))
            tmp.replace(path)
        except (requests.RequestException, OSError, RuntimeError, ValueError) as e:
            logger.warning(f"{field} f{fxx:03d}: {e}")
            return (field, fxx), None
    return (field, fxx), path


def read_npz(path):
    """(name, values, lat1d, lon1d, attrs) like point_extract.read_grid, for the .npz written by _download."""
    with np.load(path) as z:
        return Path(path).stem.split("_")[0], z["vals"].astype(np.float64), z["lat"], z["lon"], \
            {"units": str(z["units"]) if "units" in z else ""}


def download_run(run_date, run_hour, fmax, out):
    out.mkdir(parents=True, exist_ok=True)
    jobs = [(run_date, run_hour, f, x, out) for f in HOURLY for x in range(fmax + 1)]
    jobs.append((run_date, run_hour, "hsurf", 0, out))
    with ThreadPoolExecutor(max_workers=6) as ex:
        return dict(ex.map(_download, jobs))


def build_rows(grids, points, run_dt, fmax):
    """grids: {(field, fxx): (vals, lat, lon)}, hsurf at (hsurf, 0). Returns list of dict rows."""
    run_s = run_dt.strftime("%Y-%m-%dT%H:%M:%SZ")
    hs = grids.get(("hsurf", 0))
    rows = []
    for fxx in range(fmax + 1):
        valid = (run_dt + timedelta(hours=fxx)).strftime("%Y-%m-%dT%H:%M:%SZ")
        g = {f: grids.get((f, fxx)) for f in HOURLY}
        for pid, la, lo, _el in points:
            def val(f):
                return pe.bilinear(*g[f], la, lo) if g[f] is not None else float("nan")
            t, td = val("t_2m"), val("td_2m")
            kt, d = pe.wind_from_uv(val("u_10m"), val("v_10m"))
            cl = val("clcl")
            me = pe.bilinear(*hs, la, lo) if hs is not None else float("nan")
            rows.append({
                "run": run_s, "valid": valid, "lead_h": fxx, "point": pid, "model": "icon_eu",
                "t": pe.round_or_none(t - pe.KELVIN, 1), "td": pe.round_or_none(td - pe.KELVIN, 1),
                "wind_kt": kt, "wind_dir": d,
                "cloud_low_pct": None if cl != cl else int(round(min(max(cl, 0.0), 100.0))),
                "model_elev_m": pe.round_or_none(me, 1)})
    return rows


def build_json(rows, generated_at):
    """latest_points.json (docs/archive_points.md): one run, per point a series by hour."""
    runs = {r["run"] for r in rows}
    if len(runs) != 1:
        raise ValueError(f"expected one run, got {runs}")
    points = {}
    for r in rows:
        p = points.setdefault(r["point"], {"id": r["point"], "model_elev_m": r["model_elev_m"], "series": []})
        if p["model_elev_m"] is None:
            p["model_elev_m"] = r["model_elev_m"]
        p["series"].append({"valid": r["valid"], "lead_h": r["lead_h"], "t": r["t"], "td": r["td"],
                            "wind_kt": r["wind_kt"], "wind_dir": r["wind_dir"],
                            "cloud_low_pct": r["cloud_low_pct"]})
    return {"schema": "multiconvect.latest_points/1.0", "generated_at": generated_at, "source": "MultiConvect",
            "run": runs.pop(), "cadence_min": 360, "model": "icon_eu",
            "units": {"t": "degC", "td": "degC", "wind_kt": "kt", "wind_dir": "deg",
                      "cloud_low_pct": "%", "model_elev_m": "m"},
            "points": list(points.values())}


def write_json(rows, path, gen=None):
    import json
    gen = gen or datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    with open(path, "w", encoding="utf-8") as f:
        json.dump(build_json(rows, gen), f, ensure_ascii=False, separators=(",", ":"))


def write_csv(rows, path):
    with open(path, "w", newline="") as f:
        w = csv.writer(f, lineterminator="\n")
        w.writerow(COLUMNS)
        for r in rows:
            w.writerow(["" if r[c] is None else r[c] for c in COLUMNS])


def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    ap = argparse.ArgumentParser()
    ap.add_argument("--date"); ap.add_argument("--run", type=int)
    ap.add_argument("--fmax", type=int, default=30)
    ap.add_argument("--wait-min", type=int, default=0,
                    help="if the newest run (at least 4 h old) is not complete, wait up to this many minutes for it")
    ap.add_argument("--out", default="points_rows.csv")
    ap.add_argument("--json", help="also write latest_points.json to this path")
    ap.add_argument("--fog-dir", help="also write fog_fields_icon_eu.npz and fog_fields_meta.json to this directory")
    ap.add_argument("--data", default="data/points_icon")
    a = ap.parse_args()
    if a.date is None or a.run is None:
        a.date, a.run = find_latest_run(a.fmax, wait_min=a.wait_min)
    logger.info(f"ICON-EU run {a.date} {a.run:02d}z, f000-f{a.fmax:03d}")
    pts = pe.load_points(pe.fetch_json(RAW + "points.json"), pe.fetch_json(RAW + "correction_stations.json"))
    files = download_run(a.date, a.run, a.fmax, Path(a.data))
    grids = {}
    for k, p in files.items():
        if p is None:
            logger.warning(f"missing {k}")
            continue
        _n, vals, lat, lon, _at = read_npz(p)
        grids[k] = (vals, lat, lon)
    run_dt = datetime.strptime(f"{a.date} {a.run:02d}", "%Y-%m-%d %H").replace(tzinfo=timezone.utc)
    rows = build_rows(grids, pts, run_dt, a.fmax)
    write_csv(rows, a.out)
    gen = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    if a.json:
        write_json(rows, a.json, gen)
        logger.info(f"latest_points.json -> {a.json}")
    fog_failed = False
    if a.fog_dir:
        try:
            # grids keyed by DWD field name, same files that gave the point rows (no extra download)
            arrays, info = ff.build_arrays(grids, run_dt, a.fmax, ff.load_domain())
            npz, meta = ff.write_files(a.fog_dir, arrays, ff.build_meta(run_dt, gen, info))
            logger.info(f"fog fields -> {npz} ({npz.stat().st_size / 1e6:.2f} MB), {meta}")
        except Exception as e:  # independent of latest_points.json; the step still fails visibly
            logger.error(f"fog fields not written: {e}")
            fog_failed = True
    empty = sum(1 for r in rows if r["t"] is None)
    logger.info(f"{len(rows)} rows ({len(pts)} points x {a.fmax + 1} h), rows without t: {empty} -> {a.out}")
    if empty == len(rows):
        sys.exit("no values extracted")
    if fog_failed:
        sys.exit("fog fields failed")


if __name__ == "__main__":
    main()
