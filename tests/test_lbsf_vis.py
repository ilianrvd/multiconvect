"""lbsf_vis.overlay: MOSMIX visibility from airport-nowcast goes into the LBSF series by valid time."""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
import lbsf_vis as lv  # noqa: E402
import lbsf_series as ls  # noqa: E402


def doc():
    return {"series": [{"valid": "2026-12-04T10:00:00Z", "vis_m": None},
                       {"valid": "2026-12-04T11:00:00Z", "vis_m": None},
                       {"valid": "2026-12-04T12:00:00Z", "vis_m": None}]}


MOS = {"airports": {"LBSF": {"station": "15614", "issue": "2026-12-04T03:00:00Z", "stale": False,
                             "times": ["2026-12-04T10:00:00Z", "2026-12-04T11:00:00Z"], "vis_m": [800, None]}}}


def test_overlay_by_valid_time():
    d = doc()
    assert lv.overlay(d, MOS) == 1
    assert [r["vis_m"] for r in d["series"]] == [800, None, None]
    assert d["vis_source"]["station"] == "15614" and d["vis_source"]["rows"] == 1


def test_stale_or_missing_gives_nothing():
    d = doc()
    stale = {"airports": {"LBSF": dict(MOS["airports"]["LBSF"], stale=True)}}
    assert lv.overlay(d, stale) == 0 and d["vis_source"] is None
    assert lv.overlay(doc(), {}) == 0


def test_vis_not_required():
    assert "vis" not in ls.REQUIRED
    assert ls.required_ok({"vis"}, [])


if __name__ == "__main__":
    test_overlay_by_valid_time(); test_stale_or_missing_gives_nothing(); test_vis_not_required(); print("ok")
