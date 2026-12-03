"""Visibility for the LBSF table from airport-nowcast (DWD MOSMIX_L, station 15614 Sofia).

DWD stopped publishing ICON-EU VIS after 30.11.2026. Decision 03.12.2026 (Ilian): the LBSF table reads the
visibility from airport-nowcast (one source - one owner), it does not download it itself.
Source: https://ilianrvd.github.io/airport-nowcast/mosmix.json (airport-nowcast docs/formats/mosmix_json.md).
overlay() writes vis_m into the rows of lbsf_series.json by valid time; hours MOSMIX does not cover stay null.
"""
import logging

logger = logging.getLogger("lbsf_vis")
URL = "https://ilianrvd.github.io/airport-nowcast/mosmix.json"


def fetch(url=URL):
    import requests
    r = requests.get(url, timeout=30)
    r.raise_for_status()
    return r.json()


def overlay(doc, mosmix, point="LBSF"):
    """Put MOSMIX visibility into doc["series"]. Returns the number of rows filled. Adds vis_source to doc."""
    a = (mosmix or {}).get("airports", {}).get(point)
    if not a or a.get("stale"):
        doc["vis_source"] = None
        return 0
    by = {t.replace("+00:00", "Z"): v for t, v in zip(a.get("times", []), a.get("vis_m", []))}
    n = 0
    for row in doc.get("series", []):
        v = by.get(row.get("valid"))
        if v is not None:
            row["vis_m"] = int(v)
            n += 1
    doc["vis_source"] = {"source": "airport-nowcast mosmix.json (DWD MOSMIX_L)", "station": a.get("station"),
                         "issue": a.get("issue"), "rows": n}
    doc.setdefault("units", {})["vis_m"] = "m"
    return n
