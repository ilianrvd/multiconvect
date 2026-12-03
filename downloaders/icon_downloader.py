"""ICON-EU fields from DWD Open Data.

Since 2026-12-03: DWD's native-grid feed (/weather/nwp/v1/m/icon-eu/), remapped to the old regular
0.0625 deg grid over the domain by downloaders/icon_native.py (copy of the shared module in
ilianrvd/nowcasting-public). The regular lat-lon files (/weather/nwp/icon-eu/grib/) stopped after
2026-11-30. Each field is saved as a small .npz (vals, lat, lon: 1D ascending axes); the readers in
readers/icon_reader.py read it as before.
"""
import logging
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import requests

from downloaders import icon_native as icn

logger = logging.getLogger(__name__)

# Remap box: the domain in config/config.yaml plus a margin (the readers crop to the domain)
PAD_DEG = 0.5
_session = requests.Session()
_remaps = {}


def run_dt(run_date: str, run_hour: int) -> datetime:
    return datetime.strptime(f"{run_date} {run_hour:02d}", "%Y-%m-%d %H").replace(tzinfo=timezone.utc)


def _get(url: str, tries: int = 3) -> bytes:
    for k in range(tries):
        try:
            r = _session.get(url, timeout=(15, 120))
            r.raise_for_status()
            return r.content
        except requests.RequestException as e:
            if k == tries - 1 or (isinstance(e, requests.HTTPError) and e.response is not None
                                  and e.response.status_code == 404):
                raise
            logger.warning(f"[ICON] {url.rsplit('/p/', 1)[-1]} attempt {k + 1}: {e}")


def remap_for(domain: dict, weights_dir: Path) -> "icn.Remap":
    key = (domain["lat_min"], domain["lat_max"], domain["lon_min"], domain["lon_max"])
    if key not in _remaps:
        _remaps[key] = icn.Remap.for_box(domain["lat_min"] - PAD_DEG, domain["lat_max"] + PAD_DEG,
                                         domain["lon_min"] - PAD_DEG, domain["lon_max"] + PAD_DEG,
                                         str(weights_dir))
    return _remaps[key]


def save_npz(path: Path, vals, lat, lon):
    tmp = path.with_suffix(".tmp")
    with open(tmp, "wb") as f:
        np.savez_compressed(f, vals=vals, lat=lat, lon=lon)
    tmp.replace(path)


def load_npz(path: Path):
    with np.load(path) as z:
        return z["vals"], z["lat"], z["lon"]


def download_icon_field(run_date: str, run_hour: int, fxx: int, out_dir: Path,
                        field: str = "lpi_con_max", domain: dict = None) -> Path:
    """Any ICON-EU single-level field (lpi_con_max, htop_con, t_2m, hsurf, ...) on the regular grid."""
    out_dir.mkdir(parents=True, exist_ok=True)
    date_str = run_date.replace("-", "")
    prefix = "icon_lpi" if field == "lpi_con_max" else f"icon_{field}"
    out_path = out_dir / f"{prefix}_{date_str}_{run_hour:02d}z_f{fxx:03d}.npz"
    if out_path.exists():
        logger.info(f"[ICON] Already exists: {out_path.name}")
        return out_path
    if domain is None:
        import yaml
        with open(Path(__file__).resolve().parent.parent / "config" / "config.yaml") as f:
            domain = yaml.safe_load(f)["domain"]
    remap = remap_for(domain, out_dir.parent / "icon_weights")
    logger.info(f"[ICON] Downloading {field.upper()} {run_date} {run_hour:02d}z f{fxx:03d}")
    vals = icn.fetch_field(field, run_dt(run_date, run_hour), fxx, [remap], _get)[0]
    save_npz(out_path, vals, remap.lat, remap.lon)
    logger.info(f"[ICON] Done: {out_path.name}")
    return out_path


def download_icon_lpi(run_date: str, run_hour: int, fxx: int, out_dir: Path) -> Path:
    return download_icon_field(run_date, run_hour, fxx, out_dir, "lpi_con_max")


def field_ready(field: str, run_date: str, run_hour: int, fxx: int) -> bool:
    """True when the field's file for lead fxx of the run is on the server."""
    try:
        return fxx in icn.list_steps(field, run_dt(run_date, run_hour))
    except Exception as e:
        logger.info(f"[ICON] listing {field} {run_date} {run_hour:02d}z: {e}")
        return False
