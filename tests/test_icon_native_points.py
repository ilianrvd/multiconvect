"""ICON-EU from DWD's native-grid feed (since 2026-12-03): fields remapped to the old regular grid,
so the point rows and the fog fields keep their format (the old grid cropped to the domain)."""
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
import points_run as pr  # noqa: E402
import fog_fields as ff  # noqa: E402
from downloaders import icon_native as icn  # noqa: E402
from readers import icon_reader as ir  # noqa: E402
from downloaders import icon_downloader as idl  # noqa: E402

rng = np.random.default_rng(2)
_la, _lo = np.meshgrid(np.arange(38, 48, 0.05), np.arange(18, 34, 0.05), indexing="ij")
CLAT = (_la + rng.uniform(-0.01, 0.01, _la.shape)).ravel()
CLON = (_lo + rng.uniform(-0.01, 0.01, _lo.shape)).ravel()


def _old_axes(d):
    """Cell centres of the old regular ICON-EU grid inside the domain (what the regular files gave)."""
    lat = 29.5 + 0.0625 * np.arange(657)
    lon = -23.5 + 0.0625 * np.arange(1377)
    return (lat[(lat >= d["lat_min"]) & (lat <= d["lat_max"])],
            lon[(lon >= d["lon_min"]) & (lon <= d["lon_max"])])


def _fake(monkeypatch):
    calls = []

    def get(url, tries=3):
        calls.append(url)
        return url.encode()

    def decode(raw):
        u = raw.decode()
        f = re.search(r"/p/([A-Z0-9_]+)/", u).group(1)
        step = int(re.search(r"PT(\d{3})H", u).group(1))
        if f in ("CLAT", "CLON"):
            return {"CLAT": CLAT, "CLON": CLON}[f].astype(np.float32), "g62"
        return (CLAT + 0.1 * CLON + step).astype(np.float32), "g62"

    monkeypatch.setattr(idl, "_get", get)
    monkeypatch.setattr(icn, "decode", decode)
    monkeypatch.setattr(icn, "list_steps", lambda f, run, *a, **k: set(range(0, 49)))
    monkeypatch.setattr(pr, "_units", lambda raw: "K")
    idl._remaps.clear()
    pr._listings.clear()
    return calls


def test_points_and_fog_fields_keep_the_old_grid(monkeypatch, tmp_path):
    calls = _fake(monkeypatch)
    assert pr.run_complete("2026-12-03", 12, 2)
    files = pr.download_run("2026-12-03", 12, 2, tmp_path / "d")
    assert all(p is not None for p in files.values())
    grids = {k: pr.read_npz(p)[1:4] for k, p in files.items()}
    run_dt = datetime(2026, 12, 3, 12, tzinfo=timezone.utc)
    arrays, info = ff.build_arrays(grids, run_dt, 2, ff.load_domain())
    lat_old, lon_old = _old_axes(ff.load_domain())
    assert (info["ny"], info["nx"]) == (len(lat_old), len(lon_old)) and info["step_deg"] == 0.0625
    assert abs(info["lat_min"] - lat_old[0]) < 1e-6 and abs(info["lon_max"] - lon_old[-1]) < 1e-6
    rows = pr.build_rows(grids, [("LBSF", 42.6967, 23.4114, 531)], run_dt, 2)
    assert abs(rows[0]["t"] - (42.6967 + 2.34114 - 273.15)) < 0.1      # t_2m at f000
    assert sum("/p/CLAT/" in u for u in calls) == 1                     # weights once


def test_lpi_download_and_reader(monkeypatch, tmp_path):
    _fake(monkeypatch)
    d = ff.load_domain()
    p = idl.download_icon_lpi("2026-12-03", 12, 5, tmp_path / "icon")
    vals, lat, lon = ir.read_icon_lpi(p, d)
    lat_old, lon_old = _old_axes(d)
    assert vals.shape == lat.shape == lon.shape == (len(lat_old), len(lon_old))
    assert lat.min() >= d["lat_min"] and lon.max() <= d["lon_max"]
    assert idl.field_ready("lpi_con_max", "2026-12-03", 12, 48)
