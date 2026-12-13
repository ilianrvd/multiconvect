import json, sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import archive_polygons as ap


def _src(tmp, run):
    p = tmp / "sigwx_polygons.json"
    p.write_text(json.dumps({"generated_at": "2026-12-13T12:00:00Z", "source": "test", "run": run,
                             "blocks": [{"start": "2026-12-13T12:00Z", "end": "2026-12-13T18:00Z",
                                         "HIGH": None, "FRQ": None,
                                         "OCNL": {"type": "Polygon", "coordinates": [[[23, 42], [24, 42], [24, 43], [23, 42]]]}}]}))
    return p


def test_appends_once_per_run(tmp_path):
    out = tmp_path / "polygons"
    ap.main(_src(tmp_path, "Run 2026-12-13T06:00:00Z"), out)
    ap.main(_src(tmp_path, "Run 2026-12-13T06:00:00Z"), out)
    ap.main(_src(tmp_path, "Run 2026-12-13T12:00:00Z"), out)
    lines = (out / "2026-12.jsonl").read_text().splitlines()
    assert [json.loads(l)["run"] for l in lines] == ["Run 2026-12-13T06:00:00Z", "Run 2026-12-13T12:00:00Z"]


def test_missing_source_is_not_an_error(tmp_path):
    assert ap.main(tmp_path / "none.json", tmp_path / "polygons") == 0
